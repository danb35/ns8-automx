#
# Copyright (C) 2026 Dan Brown
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The reconciliation configure-module and set-domains both need after a
# state change: (re-)apply Traefik routes for every enabled/usable domain
# plus the shared node-FQDN Autodiscover route, then render + validate +
# restart automx itself (imageroot/bin/reload-automx).
#
# Route creation for a domain that doesn't have routes yet is gated on a
# live DNS check first (DESIGN.md 5.6, dns.routes_ready()) -- corrected
# 2026-09-23, reversing this module's original "create the route regardless,
# Traefik will keep retrying in the background" assumption. That assumption
# was wrong: reading traefik/traefik's pkg/provider/acme/provider.go showed
# Traefik's ACME provider only (re-)attempts a domain when its dynamic
# config changes, once, with no background retry of a domain that never got
# a cert -- so creating the route before DNS resolves doesn't just delay
# the cert, it burns the one shot the domain will ever get until something
# touches its config again, and can exhaust Let's Encrypt's per-hostname
# rate limit in the process (confirmed live, 2026-09-23: a domain enabled
# before its DNS existed hit "too many failed authorizations" within
# minutes and then sat with no certificate for over an hour, restart of
# Traefik itself being the only thing that made it try again). A domain
# skipped here is reported in "waiting_for_dns"; check-dns re-triggers
# reconcile() once its DNS turns out ready, so there's no need for the
# admin to separately re-run set-domains once DNS is in place.
#
# Six call sites reach reconcile(): set-domains, configure-module,
# restore-module, and three event handlers (mail-settings-changed,
# user-domain-changed, module-domain-changed) -- any pair of which can fire
# close together in real use (e.g. an admin's own action landing while an
# event handler is mid-run). A single render (render-automx-conf) takes
# ~20s on a real node -- NS8's task-based RPCs for mail/node data each cost
# several seconds -- and a full reconcile does two (reload-automx's own
# staged render, then automx.service's ExecStartPre render on restart), so
# ~45s is a realistic window for two reconcile() calls to overlap. Found on
# a real node, 2026-09-22: an overlapping `systemctl stop` (from one call's
# reload-automx) landed on a still-starting automx.service (another call's
# `systemctl restart` mid-ExecStartPre) and killed it with SIGTERM,
# recorded by systemd as "Result: signal" -- a real failure state, not the
# harmless "stopped because zero domains" case, and one SuccessExitStatus
# can't paper over since it's a killed signal, not a controlled exit code.
#
# A blocking flock() serializes reconcile() itself -- but that alone isn't
# enough for set-domains: it reads, mutates and writes state/domains.json
# *before* calling reconcile() (imageroot/actions/set-domains/10apply), so
# two concurrent set-domains calls can still interleave their domains.json
# writes around each other's reconcile(). Found on the same real node right
# after the reconcile()-only lock was verified: two overlapping set-domains
# calls no longer raced on SIGTERM, but automx.service still ended up
# "failed (Result: exit-code)" -- one call's `systemctl restart` completed,
# then the *other* call's already-in-flight domains.json write landed
# before that restart's own automx.service ExecStartPre re-render actually
# ran (it always re-renders from disk on every start, DESIGN.md 4.2), so
# that fresh render saw a state its own caller never intended (zero
# domains) and correctly exited EXIT_NOTHING_TO_RENDER -- which systemd
# still treats as a failed *start*, not a graceful no-op.
#
# lock() is exported so set-domains/10apply can hold the same lock across
# its own load-mutate-save of domains.json *and* the reconcile that
# follows, closing this second race at its actual source instead of only
# inside reconcile()'s own body. Every other caller only ever calls
# reconcile() with no state write of its own, so reconcile() keeps
# acquiring the lock itself for them.

import configparser
import fcntl
import os
import subprocess
import sys
from contextlib import contextmanager

import agent

from automx import dns, dnshelperclient, dnsstatus, domains, mail, node, routes, state


@contextmanager
def lock():
    """Context manager for the reconcile lock (see module docstring). Yields
    nothing; used by set-domains/10apply to hold the lock across its own
    domains.json read-modify-write plus the reconcile_locked() call that
    follows, and internally by reconcile() for every other caller."""
    lock_path = os.path.join(state.STATE_DIR, "reconcile.lock")
    lock_file = open(lock_path, "w")
    fcntl.flock(lock_file, fcntl.LOCK_EX)
    try:
        yield
    finally:
        lock_file.close()  # also releases the flock


def reconcile(rdb):
    """Re-applies routes for all enabled+usable domains and reloads automx.
    Returns {"route_failures": {domain: [(instance, response), ...]},
    "waiting_for_dns": [domain, ...], "node_route_failure": (instance,
    response)|None}. Acquires the shared lock itself -- callers that also
    need to mutate state/domains.json under the same lock (currently only
    set-domains/10apply) should use lock() + reconcile_locked() directly
    instead."""
    with lock():
        return reconcile_locked(rdb)


def served_domains():
    """The domains in the rendered automx.conf's allowlist, as a set; empty
    when nothing is rendered (render-automx-conf removes the file then)."""
    config = configparser.ConfigParser(interpolation=None)
    try:
        with open(os.path.join(state.STATE_DIR, "automx.conf"), encoding="utf-8") as f:
            config.read_file(f)
    except FileNotFoundError:
        return set()
    value = config.get("automx", "domains", fallback="")
    return {d.strip() for d in value.split(",") if d.strip()}


def reconcile_if_changed(rdb, mail_domain_names):
    """Reconciles only when the enabled domains the mail module still has
    differ from what automx.conf serves, and returns reconcile()'s result,
    or None when nothing changed.

    ns8-mail's add-domain and remove-domain publish no event (DESIGN.md
    3.2), so refresh-aliases, which already asks the mail module for its
    domains on automx-aliases.timer, calls this with them: a domain removed
    from the mail module leaves the allowlist at the next run instead of
    at the next save, and an enabled domain added back returns to it.
    Checked under the lock, so a change another caller is reconciling
    right now is not reconciled twice."""
    with lock():
        wanted = set(domains.enabled_usable(mail_domain_names, state.load_domains()))
        served = served_domains()
        if wanted == served:
            return None
        print(
            f"mail domains changed (serving {sorted(served)}, should serve {sorted(wanted)}), reconciling",
            file=sys.stderr,
        )
        return reconcile_locked(rdb)


def reconcile_locked(rdb):
    domains_state = state.load_domains()
    settings = state.load_settings()
    module_id = os.environ["MODULE_ID"]

    try:
        _mail_module_id, _hostname, _user_domain, mail_domain_names = mail.get_instance_info(rdb)
    except (mail.MailNotFound, mail.MailNotConfigured):
        mail_domain_names = set()

    enabled_domains = domains.enabled_usable(mail_domain_names, domains_state)

    # Serving a domain settles which mail module this instance belongs to
    # (DESIGN.md decision #15). No domain usable means nothing to keep, and
    # the administrator may be about to choose.
    if enabled_domains:
        mail.ensure_bound(rdb)

    # Neither is needed at all with zero enabled domains -- get_node_fqdn()
    # is its own NS8 task RPC, not worth paying for on every reconcile of
    # an unused instance.
    target_fqdn = None
    dnshelper_target = None
    if enabled_domains:
        target_fqdn = settings.get("service_host") or node.get_node_fqdn()
        dnshelper_target = dnshelperclient.find_instance()

    route_failures = {}
    waiting_for_dns = []
    for domain in enabled_domains:
        # A domain that already has routes keeps them regardless of what a
        # live DNS check says right now -- never tear down a working route
        # (and force Traefik to burn a fresh Let's Encrypt attempt) over a
        # transient dnshelper/resolver hiccup. The DNS gate below only ever
        # applies to a domain's first route creation (DESIGN.md 5.6, dns.py
        # routes_ready()).
        if not routes.domain_route_exists(module_id, domain):
            dns_status = dnsstatus.domain_dns_status(domain, target_fqdn, dnshelper_target)
            if not dns.routes_ready(dns_status):
                waiting_for_dns.append(domain)
                continue

        failures = routes.set_domain_routes(module_id, domain, settings["http2https"])
        if failures:
            route_failures[domain] = failures

    node_route_failure = None
    if enabled_domains:
        node_failures = routes.set_node_autodiscover_routes(module_id, target_fqdn, settings["http2https"])
        if node_failures:
            node_route_failure = node_failures[0]
    else:
        routes.delete_node_autodiscover_routes(module_id)

    reload_result = subprocess.run(
        [os.path.join(os.environ["AGENT_INSTALL_DIR"], "bin", "reload-automx")],
        capture_output=True,
        text=True,
    )
    if reload_result.returncode != 0:
        print(reload_result.stderr, file=sys.stderr, end="")

    # Pick up a changed alias setting or domain list without waiting for
    # the timer (imageroot/bin/refresh-aliases). --no-block: it calls the
    # mail module and must not hold the reconcile lock. Harmless when
    # automx isn't running: the map is only read by the running container.
    if enabled_domains:
        agent.run_helper("systemctl", "--user", "start", "--no-block", "automx-aliases.service")

    return {
        "route_failures": route_failures,
        "waiting_for_dns": waiting_for_dns,
        "node_route_failure": node_route_failure,
        "reload_failed": reload_result.returncode != 0,
    }
