# ns8-automx

Email client autoconfiguration for [NethServer 8](https://github.com/NethServer/ns8-core)
mail domains, built on [croessner/automx](https://github.com/croessner/automx). Clients
that are given only an email address (Thunderbird via Mail Autoconfig, Outlook and phones'
Exchange setup via Microsoft Autodiscover, Apple devices via a `.mobileconfig` profile,
optionally signed with the server's own certificate) discover the IMAP and SMTP settings of
the NS8 mail server on their own, with the correct login name and display name looked up
from the domain's accounts provider (OpenLDAP or Samba AD), also for a mail alias. The
calendars and contacts (CalDAV/CardDAV) or ActiveSync server of an installed Nextcloud,
SOGo or WebTop can be published along with mail.

**Administering it?** The [user guide](docs/USER-GUIDE.md) explains enabling domains,
publishing their DNS records (with or without dnshelper), settings, and sharing a
download link with your users. [TERMS.md](TERMS.md) says what data goes where. This README is
for people who build, test or work on the module itself.

See [DESIGN.md](DESIGN.md) for the full design, including the NS8 platform facts it
depends on, why it uses automx's `script` LDAP backend instead of the native one, and the
findings from testing it against real NS8 nodes.

## Status

Every step of [DESIGN.md](DESIGN.md)'s design is implemented and has been exercised on
real NS8 nodes, across six separate real-node passes: the core autoconfig/Autodiscover/
mobileconfig path against both OpenLDAP (`rfc2307`) and Samba AD (`ad`) accounts
providers; the manual and dnshelper-backed DNS flows, including
`not_permitted`, `conflict`, create, overwrite and the dnshelper-coverage-
added-later ordering case; the alias-address fallback (aliases resolve to their owner's
login since 0.2.0); the LDAP-unreachable fallback; Traefik
route and certificate creation; disabling a domain; backup and restore into a new
instance; and module removal. A final pass reran the whole stack (accounts provider,
mail, automx, dnshelper) from scratch on a freshly reverted node with no new findings.
See DESIGN.md section 9 for the detailed log of what was tested and what each real-node
pass found and fixed.

A seventh pass, against a real internet-accessible node with a real public domain and a
real Let's Encrypt CA, found and fixed two real issues that the earlier LAN-only passes
couldn't have surfaced: an SRV-record bug in ns8-dnshelper's Cloudflare provider (fixed
upstream, released as dnshelper 0.2.1), and a design flaw where a domain's Traefik routes
were created before its DNS existed, permanently losing their one shot at a Let's Encrypt
certificate. Routes are now deliberately held back until DNS is ready (DESIGN.md 5.6).

Real client testing is done: Betterbird (a Thunderbird fork, Autoconfig), Outlook LTSC
(Autodiscover) and Apple Mail on macOS (`.mobileconfig`) have all been confirmed working
against the live node. Parula has also been confirmed working, though which autodiscovery
mechanism it used is not known. This also resolved the `http2https` default (DESIGN.md VERIFY item
6): kept at its default `true`, since no client needed a plain-HTTP fallback.

`tests/integration/` has been run against a real node (an eighth pass, which found and fixed a
readiness gap and a redundant restart after first enabling a domain). It does not yet cover route
and certificate creation, dnshelper, or Samba AD, which need a node with those set up and inbound
internet access; those were exercised manually in the earlier passes.

v2 (0.2.0, see DESIGN.md section 2) adds CalDAV/CardDAV and ActiveSync from Nextcloud,
SOGo or WebTop, alias resolution, signed Apple profiles, and the capitalized
`/Autodiscover/Autodiscover.xml` path (served by automx itself since 3.0.0-beta.5, where
that change was contributed upstream). It was tested on Rocky 9 and Debian 13 nodes, a public node with real Let's
Encrypt certificates, an iPhone (iOS 26.7) and a Mac (macOS 15.8):

- The signed profile shows as signed on iOS and without the "Unverified" warning on macOS,
  and its Nextcloud calendars and contacts work.
- An iPhone's own Exchange account setup found SOGo's ActiveSync server through automx and
  synced a calendar event, asking for the password once (a profile asks once per account).
  It first tried Autodiscover v2, which automx does not serve, then used the capitalized
  Autodiscover path: the first real client seen on it.
- Nextcloud is offered only when it runs on the same node as automx.

Still unconfirmed with real clients: SOGo and WebTop calendars and contacts through the
profile's CalDAV/CardDAV accounts, Thunderbird with an ActiveSync entry in Autoconfig, and
Outlook with ActiveSync. See DESIGN.md section 2 for the details.

0.3.0 binds each instance to one mail server, chosen in Settings and stored by its module UUID,
instead of using whichever mail module it found first, and narrows the module's permissions to
core's `reader` role on the mail module and Traefik (both asked for in the NethForge review). It was
tested on a two-node cluster with a mail server on each node (Rocky 9 and Debian 13), including
switching between them, a second and third instance competing for them, and a restore, and on the
public node with its real certificate and DNS. See DESIGN.md 3.2 and decisions #15 and #16.

0.4.0 lets each domain have its own display names, alias resolution, and calendar, contacts and
ActiveSync providers, set under **Domain settings** on the Domains page, with Settings holding the
defaults. An instance without per-domain settings serves exactly what it did before. It was tested on
the two-node LAN cluster with SOGo, WebTop and Nextcloud, reading the Autoconfig, MobileSync and Apple
profile answers for a user and an alias on two domains with different settings. See DESIGN.md 12.

Not in scope: PACC, Autodiscover v2, several mail instances at once. See DESIGN.md
section 2 and 12.

## Limitations

- **automx 3 is still in beta upstream.** The image is built from a pinned tag (`AUTOMX_REF` in the
  `Containerfile`).
- **One mail server per instance.** An instance serves one mail module, with its one user domain,
  chosen in Settings and stored by its UUID (`MAIL_SERVER`), so it survives a move or restore of
  that module. With nothing chosen, automx uses the nearest mail module no other instance uses, and
  records it once a domain is enabled; if every mail module is taken, it serves nothing until one is
  chosen. A cluster with several mail servers needs one automx per mail server, each on its own
  node. Settings refuses a mail server another instance uses, since both would write the same DNS
  records; a clone or a restore alongside the original keeps the same binding, so change one of
  them.
- **One instance per node** (`org.nethserver.max-per-node=1`): every instance publishes the same
  Autodiscover paths on the node's FQDN. The Software center and `add-module` refuse a second one
  on a node, for an install, a clone or a restore. `add-module --force` skips the check for a test.
- **Some settings apply to all domains.** Display names, alias resolution and the groupware
  providers can be set per domain; the mail server, service host, HTTP redirection and profile
  signing apply to every domain of an instance.
- **Something else answering on the bare mail domain can take Outlook first.** Outlook asks
  `https://<domain>/autodiscover/autodiscover.xml` before `autodiscover.<domain>`, so if WebTop or
  any other web service answers there, Outlook uses that answer and never reaches automx. That
  address belongs to whatever serves the domain's website, which automx doesn't route. Thunderbird
  asks `autoconfig.<domain>` first, so it isn't affected.
- **Nextcloud must be on automx's node**, since its host is read from a Traefik route.
- **A shared alias can't be resolved**: an alias that delivers to several users, a group, a public
  folder or an external address. Its users type their own login. New aliases take up to 15 minutes
  to appear, since the mail module publishes no event when an address changes.
- **No rate limiting.** automx has none of its own, and the module adds none at Traefik.
- **Moving to another node is untested.** The code path is the one a clone uses, which is tested.
- **Deleting the service host's certificate** does not stop signing until automx's next render,
  because ns8-traefik publishes no event for it. The copy it holds is still a valid certificate.

For how the data is handled, see [TERMS.md](TERMS.md).

## Install

### From the Software center (recommended)

automx is published in [NethForge](https://github.com/NethServer/ns8-nethforge), the NethServer
community's software repository. Every NS8 cluster already has the repository, but it is disabled by
default, so enable it once:

1. In the cluster admin UI, open **Settings → Software repositories**, open the menu on the
   `nethforge` row and choose **Enable**.
2. Open the **Software center**, find **automx**, and click **Install**.

Or enable the repository from a shell on the leader node:

    api-cli run alter-repository --data '{"name":"nethforge","status":true}'

With the repository enabled, new releases are offered as updates in the Software center like any
other app. NethForge rebuilds its index several times a day, so a release can take some hours to
appear. The optional [dnshelper](https://github.com/danb35/ns8-dnshelper) is in NethForge too.

**If you installed from `danb35.github.io/ns8-repomd`:** automx is no longer listed there. Your
instance keeps running and needs no reinstall; enable NethForge as above and it is offered updates
again, because NS8 matches an installed module to a repository by its image
(`ghcr.io/danb35/automx`). You can then remove the old repository, unless you use another module
still published there.

### From the command line

Instantiate the module with:

    add-module ghcr.io/danb35/automx:latest 1

The output of the command returns the instance name:

    {"module_id": "automx1", "image_name": "automx", "image_url": "ghcr.io/danb35/automx:latest"}

To install a particular release instead of the newest build, use its tag in place of `latest`,
for example `ghcr.io/danb35/automx:0.1.1`.

Then open the module's page in the NS8 admin UI, or see the
[user guide](docs/USER-GUIDE.md) for the full walkthrough.

## Actions

Each action has `validate-input.json` and `validate-output.json` under
`imageroot/actions/<action>/`. Schemas accept `null` as well as `{}` for the
argument-less ones, since the admin UI sends no payload.

| Action | Purpose |
|---|---|
| `configure-module` | Settings: the mail server (`mail_server`, a mail module's UUID), service host override (default: this node's own FQDN), `http2https` default, `display_names`, `resolve_aliases` and `sign_profiles` toggles, and the groupware modules (`dav_module`, `activesync_module`) whose endpoints are published. Refuses a mail server another automx instance uses. Starts the service once at least one domain is enabled. |
| `get-configuration` | Settings plus a summary (enabled domain count, mail hostname, user domain, dnshelper presence, signing status) for the Status page, the cluster's mail servers with any other instance using each, and the groupware modules that can provide CalDAV/CardDAV or ActiveSync for each. |
| `get-domains` | The mail module's domains merged with the module's own enable/disable state: enabled flag, the domain's own settings and the settings that apply to it, route status, DNS status per record, orphan flag. |
| `set-domains` | Enable or disable one or more domains; applies Traefik routes, renders `automx.conf`, validates it, reloads the service. |
| `set-domain-settings` | For one domain: its own `display_names`, `resolve_aliases`, `dav_module` and `activesync_module`, replacing any it had. A setting left out follows `configure-module`'s value; `null` for a groupware module means none for that domain. Re-renders and reloads. |
| `check-dns` | Recompute DNS status for one domain (through dnshelper if it covers the zone, otherwise by asking the zone's authoritative DNS servers). Also creates a domain's routes once its CNAME records are in place. |
| `apply-dns` | For one domain: `create` (missing records) or `overwrite` (conflicting ones), each after a `dry_run` preview. dnshelper only. |
| `get-dns-plan` | The exact records to create, for the manual path (no dnshelper, or a zone it doesn't manage). |
| `get-dnshelper-status` | Whether dnshelper is present and, per domain, whether its zone is managed and whether this module is allowed to change it — what the UI needs to say exactly what's missing. |
| `get-profile-link` | For one enabled domain: automx's own unauthenticated mobileconfig form URL and a ready-to-embed HTML snippet. No state change, no call to automx itself. |

## How it fits together

- **Per-domain settings**: `[global]` in `automx.conf` carries the defaults from Settings, and a
  domain whose own settings change what it hands out gets a complete section of its own, which
  automx uses instead of `[global]`. Alias resolution needs no section: `refresh-aliases` leaves
  out the aliases of domains where it is off. See DESIGN.md 12.
- **Mail server**: an instance serves one mail module, stored as `MAIL_SERVER` (its module
  UUID) in the environment, where other instances can see it and refuse the same one. With
  nothing stored, the nearest mail module no other instance uses is the default, recorded once
  a domain is enabled. See DESIGN.md 3.2.
- **Mail domains and users**: `automx.conf` is rendered from the mail module's own
  domains (`list-domains`, allowed by `mail@any:reader`, core's built-in role for `get-*`,
  `list-*`, `show-*` and `read-*` actions), its hostname and user domain (read from Redis) and
  the domain's LDAP/AD parameters via `agent.ldapproxy.Ldapproxy()` (`cluster:accountconsumer`).
  See DESIGN.md 3.1–3.3.
- **Login/display-name lookup** does not use automx's native `backend = ldap`: it cannot
  express "match the login attribute against the local part, else match `mail` against
  the full address" in a single filter, and it hard-fails instead of falling back on a
  miss. `imageroot/bin/automx-ldap-lookup`, invoked through automx's `script` backend,
  does the two-step lookup itself and always exits 0 with a fallback (the bare address,
  no display name) on a miss or an unreachable directory. A mail alias that delivers to one
  user is looked up as that user, from a map `imageroot/bin/refresh-aliases` builds from the
  mail module's addresses every 15 minutes. See DESIGN.md 3.3 and 2.
- **Traefik routes** (`traefik@node:routeadm`) publish `autoconfig.<domain>` and
  `autodiscover.<domain>` for each enabled domain, plus routes on the node's own FQDN
  restricted to the Autodiscover path in both spellings (SRV records point there). See
  DESIGN.md 3.4/4.4.
- **Profile signing** (optional) reads the service host's certificate from Traefik
  (`get-certificate`, allowed by `traefik@node:reader`) and has automx sign `.mobileconfig` profiles with it; a
  certificate automx can't use is skipped with the reason shown in Settings. See
  `imageroot/pypkg/automx/signing.py`.
- **Secrets in task records**: NS8 keeps each task's output in Redis for hours, unmasked. No
  automx action outputs a secret, and automx avoids starting tasks on other modules whose
  output holds one: it reads the mail hostname and user domain from Redis instead of ns8-mail's
  `get-configuration`, which returns the LDAP bind password. Traefik's `get-certificate` returns
  the certificate's private key; with signing on, automx asks for it only when the certificate
  it holds may be out of date, so a copy of the key stays in Traefik's task records for some
  hours after each of those. `tests/unit/test_task_secrets.py` lists every action automx starts
  and what it returns. See DESIGN.md 8.
- **Groupware** (CalDAV/CardDAV, ActiveSync) is read from the chosen module's own
  environment in Redis (SOGo, WebTop) or its Traefik route (Nextcloud, same node only),
  and offered only when it is bound to the mail instance's user domain (and, for
  ActiveSync, uses the same mail module). See `imageroot/pypkg/automx/groupware.py`.
- **DNS records** (`autoconfig.<domain>`, `autodiscover.<domain>`,
  `_autodiscover._tcp.<domain>`) are managed directly through
  [ns8-dnshelper](https://github.com/danb35/ns8-dnshelper)
  (`dnshelper@cluster:dnswriter`) when it is present and covers the zone, or shown as
  copyable instructions otherwise. See [Using dnshelper](#using-dnshelper) below and
  DESIGN.md section 5.

## Using dnshelper

dnshelper is optional. If it isn't installed, or doesn't manage a domain's zone,
`get-domains`/`check-dns` ask the zone's authoritative DNS servers instead (or the node's
own resolver, if those can't be reached) and the UI shows what to create by hand. A
domain's routes are created once both of its CNAME records are in place.

If it is installed, this module still starts out with **no access**: dnshelper denies
every module everything until an administrator adds a rule for it. Add one on
dnshelper's own Access page, or with `set-policy`:

```json
{"caller": "module/automx1", "zones": ["example.com"], "access": "write",
 "names": ["autoconfig", "autoconfig.*", "autodiscover", "autodiscover.*",
           "_autodiscover._tcp", "_autodiscover._tcp.*"],
 "types": ["CNAME", "SRV"]}
```

(Replace `module/automx1` with this module's actual instance id, and list the zones
dnshelper should let it manage — `["*"]` for all of them.) The Domains page's DNS status
dialog shows this same suggested rule, with the real zone name filled in, whenever a
domain's zone is managed by dnshelper but not yet covered by a rule.

That rule only covers *creating* CNAME/SRV records or replacing a same-type CNAME/SRV
value. **Overwriting a record of a different type** (for example, an existing A record
where automx wants a CNAME) additionally needs a rule that also allows the conflicting
type at the same names — add it, or `types: ["*"]`, if you expect that case. See
DESIGN.md 5.3.6.

Access is re-checked live on every `get-domains`/`check-dns` call, not cached — so
installing dnshelper (or adding zone coverage, or granting the rule) after this module
was already configured takes effect immediately, with no need to disable and re-enable
the domain. Confirmed on a real node; see DESIGN.md section 9.

## Backup and restore

**What is backed up** (`imageroot/etc/state-include.conf`): `state/domains.json` (the
enable/disable flag per domain) and `state/settings.json`. `automx.conf` itself is not
backed up — it's a pure function of these two files plus live discovery data (mail
domains, LDAP parameters), regenerated on every service start, and it contains the LDAP
bind password.

The platform backs up `state/environment` too, and `restore-module/06copyenv` puts the mail
server binding (`MAIL_SERVER`) back from it. A mail module restored in place keeps its UUID, so
the binding still fits.

Restore re-runs the renderer, re-creates Traefik routes and DNS status, and tolerates
the mail module or accounts provider not being present yet. It has been exercised on a
real node: back up, restore into a *new* instance (not overwriting the original), and
confirm the restored instance's service, domain state, settings and actual autoconfig
responses are all correct — see DESIGN.md section 9 for the details.

Cloning the module, or moving it to another node, re-creates the routes the same way,
and so does every update, so route changes in a new release reach existing instances.
On a move, a domain's routes wait until its DNS points at the new node. The update and
a clone on the same node have been tested on a real node; a move to another node has not.

## Admin UI

Vue 2 with Carbon and `ns8-ui-lib`, in `ui/`. Three pages besides About: Status, Domains
(the DNS status, domain settings and profile-link dialogs live here), and Settings. See the
[user guide](docs/USER-GUIDE.md) for what each one does. `ui/dev/` has a harness that runs the built
UI outside NS8 with canned data, and the script that takes the user guide's screenshots (see its
[README](ui/dev/README.md)).

```bash
cd ui && yarn install && yarn build
```

## Container, volumes and environment

The module runs one rootless container, `automx`, from the `automx-app` image built by this
repository. It publishes its port 8000 on the node's loopback only, runs as the module's own user
with a read-only root filesystem and a tmpfs on `/tmp`, and is reached only through Traefik.

It has no named volumes. These paths under the module's state directory are bind-mounted read-only:

| Host path (`state/`) | In the container | Contents | Backed up |
|---|---|---|---|
| `automx.conf` | `/etc/automx/automx.conf` | Rendered configuration | No, regenerated on each start |
| `ldap-lookup.json` | `/etc/automx/ldap-lookup.json` | Directory connection and bind password, mode 0600 | No, regenerated on each start |
| `aliases/` | `/etc/automx/aliases` | Alias map | No, rebuilt by `automx-aliases.timer` |
| `signing/` | `/etc/automx/signing` | Certificate and key, only when signing is on | No, read from Traefik again |

`state/domains.json` and `state/settings.json` hold the module's own state. They are backed up,
along with `state/environment`, which the platform backs up for every module.

The module sets one environment variable of its own, and reads the rest, which the platform
provides:

| Variable | Purpose |
|---|---|
| `MAIL_SERVER` | Set by the module: the UUID of the mail module it serves. Other instances read it to refuse the same one |
| `TCP_PORT` | The node port allocated to the module (`org.nethserver.tcp-ports-demand=1`) |
| `AUTOMX_APP_IMAGE` | The image to run, from the `org.nethserver.images` label |
| `MODULE_ID`, `AGENT_INSTALL_DIR` | Used by the actions and scripts, as in any module |

## Maintenance

- **Don't edit `state/automx.conf` or `state/ldap-lookup.json`.** Both are rewritten each time the
  service starts. Change the settings instead.
- **Updating automx itself:** change `AUTOMX_REF` in the `Containerfile`. automx 3.0 needs Python
  3.14, and `renovate.json` holds the Python image back to match.
- **Logs:** the module's log in the admin UI, or `journalctl` on the node. automx's own access log
  has only the method, path and status of each request.

## Development

Agent guidance for this repository is in [AGENTS.md](AGENTS.md), [AGENTS-backend.md](AGENTS-backend.md)
and [AGENTS-frontend.md](AGENTS-frontend.md); read the matching one before working in
`imageroot/` or `ui/`. Consuming dnshelper from this module's own code follows the
contract in `ns8-dnshelper`'s own README, checked out alongside this repository — see
`CLAUDE.md` for the exact path convention this repository expects.

The automx application itself is built from source in `build-images.sh`, pinned to a
specific upstream tag: the published `ghcr.io/croessner/automx` image never installs
automx's own `ldap` extra, so it can't be used as-is. See DESIGN.md 4.5 for why, and for
what was confirmed by actually building and running the resulting image locally.

## Testing on a node

`tests/integration/` follows `ns8-dnshelper`'s own `tests/integration/` structure: a
re-runnable script against a real node. Unlike dnshelper's version, it does not set up
the mail domain or accounts provider itself — see `tests/integration/README.md` for what
the node must already have. It installs the published image and covers install,
domains, the LDAP lookup, the capitalized Autodiscover path, alias resolution, DNS status,
backup/restore and removal, and passes on Rocky 9 and Debian 13. The route/certificate,
dnshelper, Samba AD, groupware and signing scenarios were exercised manually, as recorded in
DESIGN.md sections 2 and 9.

The Robot suite in `tests/` is the smoke test CI runs (`test-module.sh`):

```bash
./test-module.sh <NODE_ADDR> ghcr.io/danb35/automx:latest
```

It runs on a throwaway CI node with no mail module present, so it confirms
`set-domains` degrades cleanly (a `validation-failed` on an unknown domain, not a crash)
rather than exercising the full enable-a-domain path, which needs the real infrastructure
`tests/integration/` and the manual passes in DESIGN.md cover instead.

Its `ui`-tagged case takes screenshots of every page, with the empty states since there is no mail
module. It runs on its own when the commit being tested changes `ui/` or `build-images.sh`, which
includes Renovate's pull requests. Only that commit is compared with its parent, not the whole pull
request, so a pull request whose last commit is docs only or a merge from `master` gets none. Run the
"Test module" workflow by hand on the branch with `ui_tests` on, for example
`gh workflow run test-module.yml --ref <branch> -f ui_tests=true -f debug_shell=false`. On a pull
request the images go to the `ci-screenshots` branch and are linked from a comment; otherwise they are
in the run's artifacts.

## UI translation

English is the source language, in `ui/public/i18n/en/translation.json`. German, Spanish,
French, Italian, Portuguese and Brazilian Portuguese (matching `ns8-dnshelper`'s target
languages) were translated directly from it and have not been reviewed by native speakers.
Basque (`eu`) has only the ns8-kickstart template's strings, and the rest falls back to English.

Translations are under the module's license, GPL-3.0-or-later. NethForge modules get a component in
the [NS8 Weblate project](https://hosted.weblate.org/projects/ns8/), which is created by the
NethForge maintainers during review.

## Author

[Dan Brown](https://community.nethserver.org/u/dan)
