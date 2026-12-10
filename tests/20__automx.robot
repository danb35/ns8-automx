*** Settings ***
Documentation     automx with the stack of 10__stack: the looked-up login, display name and
...               alias, a domain's own settings, SOGo in all three protocols, a mail domain
...               outside dnshelper's zones and one that leaves the mail module, the DNS
...               records through dnshelper and the routes that wait for them (DESIGN.md 5.3,
...               5.4, 5.6), requests through Traefik and signed profiles.
...
...               On the update leg automx is first installed from NethForge's stable release
...               and configured there, then updated to the image under test, and everything
...               after the update checks that the configuration came through it.
Resource          automx.resource

*** Test Cases ***
Install automx
    IF    '${SCENARIO}' == 'update'
        ${id} =    Install module    automx
    ELSE
        ${id} =    Install module    ${IMAGE_URL}
    END
    Set Global Variable    ${AUTOMX_ID}    ${id}

Configure automx on the mail module
    Run action    module/${AUTOMX_ID}/configure-module    {"http2https":false,"display_names":true}
    ${config} =    Run action    module/${AUTOMX_ID}/get-configuration    {}
    Should Be Equal    ${config}[mail_hostname]    ${MAIL_HOST}
    Should Not Be Equal    ${config}[mail_server]    ${None}
    Should Be True    ${config}[dnshelper_present]
    Set Suite Variable    ${MAIL_SERVER}    ${config}[mail_server]

Enable the mail domain
    ${out} =    Run action    module/${AUTOMX_ID}/set-domains    {"domains":{"${MAIL_DOMAIN}":{"enabled":true}}}
    Should Be Equal    ${out}[route_failures]    ${{ [] }}
    # dnshelper manages the zone, but automx has no access rule yet, so its
    # DNS cannot be ok and the domain's routes wait for it
    Should Be Equal    ${out}[waiting_for_dns]    ${{ [$MAIL_DOMAIN] }}

Give the domain its own settings
    Run action    module/${AUTOMX_ID}/set-domain-settings
    ...    {"domain":"${MAIL_DOMAIN}","overrides":{"display_names":false}}

Update automx to the image under test
    Skip If    '${SCENARIO}' != 'update'    scenario is ${SCENARIO}, nothing to update
    # A route missing before the update, as one added in a later release is:
    # update-module.d/30reconcile must create it (DESIGN.md 4.2).
    ${route} =    Set Variable    ${AUTOMX_ID}-node-autodiscover-1
    ${exists} =    Traefik route exists    ${route}
    Should Be True    ${exists}
    ${traefik} =    Traefik ID
    Run action    module/${traefik}/delete-route    {"instance":"${route}"}
    Run action    update-module    {"module_url":"${IMAGE_URL}","instances":["${AUTOMX_ID}"],"force":true}
    ${image} =    Execute Command    redis-cli HGET module/${AUTOMX_ID}/environment IMAGE_URL
    Should Be Equal    ${image}    ${IMAGE_URL}
    ${exists} =    Traefik route exists    ${route}
    Should Be True    ${exists}    the update did not re-create ${route}

Check that the settings are kept
    ${config} =    Run action    module/${AUTOMX_ID}/get-configuration    {}
    Should Be Equal    ${config}[http2https]    ${False}
    Should Be Equal    ${config}[display_names]    ${True}
    Should Be Equal    ${config}[mail_server]    ${MAIL_SERVER}
    ${entry} =    Domain entry    ${AUTOMX_ID}
    Should Be True    ${entry}[enabled]
    Should Be Equal    ${entry}[overrides]    ${{ {'display_names': False} }}
    Should Be Equal    ${entry}[route_status]    waiting_for_dns

Check that automx is running
    ${status} =    Run action    module/${AUTOMX_ID}/get-status    null
    ${service} =    Evaluate    next(s for s in $status['services'] if s['name'] == 'automx')
    Should Be True    ${service}[active] and not ${service}[failed]

Check the looked-up login and the domain's own display-name setting
    ${body} =    Autoconfig    ${AUTOMX_ID}    ${TEST_LOGIN}@${MAIL_DOMAIN}
    Should Contain    ${body}    <username>${TEST_LOGIN}</username>
    # display names are on by default but off for this domain
    Should Not Contain    ${body}    ${TEST_DISPLAY_NAME}
    ${conf} =    Execute Command    runagent -m ${AUTOMX_ID} cat automx.conf
    Should Contain    ${conf}    [${MAIL_DOMAIN}]

Check that the alias resolves to its owner
    # the alias map is refreshed a few seconds after automx starts
    Wait Until Keyword Succeeds    2 min    5 s
    ...    Autoconfig login should be    ${AUTOMX_ID}    ${TEST_ALIAS}@${MAIL_DOMAIN}    ${TEST_LOGIN}

Check that the domain's own display-name setting can be removed
    Run action    module/${AUTOMX_ID}/set-domain-settings    {"domain":"${MAIL_DOMAIN}","overrides":{}}
    ${body} =    Autoconfig    ${AUTOMX_ID}    ${TEST_LOGIN}@${MAIL_DOMAIN}
    Should Contain    ${body}    <displayName>${TEST_DISPLAY_NAME}</displayName>

Check SOGo in all three protocols
    ${config} =    Run action    module/${AUTOMX_ID}/get-configuration    {}
    ${sogo} =    Evaluate    next(c for c in $config['groupware'] if c['module_id'] == '${SOGO_ID}')
    Should Be Equal    ${sogo}[dav_url]    https://${SOGO_HOST}/SOGo/dav/
    Should Be Equal    ${sogo}[activesync_url]    https://${SOGO_HOST}/Microsoft-Server-ActiveSync
    Run action    module/${AUTOMX_ID}/configure-module
    ...    {"dav_module":"${SOGO_ID}","activesync_module":"${SOGO_ID}"}
    ${address} =    Set Variable    ${TEST_LOGIN}@${MAIL_DOMAIN}
    ${body} =    Autoconfig    ${AUTOMX_ID}    ${address}
    Should Contain    ${body}    https://${SOGO_HOST}/SOGo/dav/
    Should Contain    ${body}    https://${SOGO_HOST}/Microsoft-Server-ActiveSync
    ${type} =    Apple profile    ${AUTOMX_ID}    ${address}
    Should Be Equal    ${type}    application/x-apple-aspen-config
    ${profile} =    Execute Command    cat /root/automx-ci-profile
    Should Contain    ${profile}    com.apple.mail.managed
    Should Contain    ${profile}    com.apple.caldav.account
    Should Contain    ${profile}    com.apple.carddav.account
    Should Contain    ${profile}    <string>${TEST_LOGIN}</string>
    ${body} =    Autodiscover    ${AUTOMX_ID}    ${address}    mobilesync
    Should Contain    ${body}    https://${SOGO_HOST}/Microsoft-Server-ActiveSync

Check that a domain can leave out calendars and contacts
    Run action    module/${AUTOMX_ID}/set-domain-settings
    ...    {"domain":"${MAIL_DOMAIN}","overrides":{"dav_module":null}}
    ${body} =    Autoconfig    ${AUTOMX_ID}    ${TEST_LOGIN}@${MAIL_DOMAIN}
    Should Not Contain    ${body}    /SOGo/dav/
    Should Contain    ${body}    /Microsoft-Server-ActiveSync
    # Not a groupware module: refused, and the domain's settings stay as they were
    Action should fail    module/${AUTOMX_ID}/set-domain-settings
    ...    {"domain":"${MAIL_DOMAIN}","overrides":{"activesync_module":"${MAIL_ID}"}}
    ${entry} =    Domain entry    ${AUTOMX_ID}
    Should Be Equal    ${entry}[overrides]    ${{ {'dav_module': None} }}
    Run action    module/${AUTOMX_ID}/set-domain-settings    {"domain":"${MAIL_DOMAIN}","overrides":{}}

Check a mail domain outside dnshelper's zones
    Run action    module/${MAIL_ID}/add-domain
    ...    {"domain":"${OTHER_DOMAIN}","addusers":true,"addgroups":false,"addaliases":false,"catchall":null,"bccaddr":null,"description":"automx CI"}
    ${names} =    Domain names    ${AUTOMX_ID}
    Should Contain    ${names}    ${OTHER_DOMAIN}
    ${out} =    Run action    module/${AUTOMX_ID}/set-domains    {"domains":{"${OTHER_DOMAIN}":{"enabled":true}}}
    Should Contain    ${out}[waiting_for_dns]    ${OTHER_DOMAIN}
    # Looked up from the node by automx-dns-check, in the automx-app image:
    # nothing resolves a .test name, so every record is missing. "unknown"
    # would mean the lookup itself failed, as it did when the image's
    # entrypoint swallowed the command (DESIGN.md 9).
    ${out} =    Run action    module/${AUTOMX_ID}/check-dns    {"domain":"${OTHER_DOMAIN}"}
    ${dns} =    Set Variable    ${out}[results][0][dns]
    Should Not Be True    ${dns}[managed]
    ${values} =    Evaluate    sorted(set(r['status'] for r in $dns['records']))
    Should Be Equal    ${values}    ${{ ['missing'] }}
    ${conf} =    Execute Command    runagent -m ${AUTOMX_ID} grep '^domains' automx.conf
    Should Contain    ${conf}    ${OTHER_DOMAIN}

Check that a domain removed from the mail module is orphaned
    Run action    module/${MAIL_ID}/remove-domain    {"domain":"${OTHER_DOMAIN}"}
    ${out} =    Run action    module/${AUTOMX_ID}/get-domains    {}
    ${entry} =    Evaluate    next(d for d in $out['domains'] if d['domain'] == '${OTHER_DOMAIN}')
    Should Be True    ${entry}[enabled] and ${entry}[orphaned]
    Should Be Equal    ${entry}[route_status]    not_configured
    # ns8-mail's remove-domain publishes no event: automx-aliases.timer's run
    # notices the change and reconciles (DESIGN.md 3.2). It runs every 15
    # minutes, so start its service now instead of waiting for it.
    Execute Command    runagent -m ${AUTOMX_ID} systemctl --user start --no-block automx-aliases.service
    Wait Until Keyword Succeeds    3 min    5 s
    ...    Served domains should not contain    ${AUTOMX_ID}    ${OTHER_DOMAIN}
    # Disabling an orphan is allowed, and keeps the flag reported
    Run action    module/${AUTOMX_ID}/set-domains    {"domains":{"${OTHER_DOMAIN}":{"enabled":false}}}
    ${out} =    Run action    module/${AUTOMX_ID}/get-domains    {}
    ${entry} =    Evaluate    next(d for d in $out['domains'] if d['domain'] == '${OTHER_DOMAIN}')
    Should Be True    not ${entry}[enabled] and ${entry}[orphaned]

Check that DNS waits for an access rule
    ${statuses}    ${dns} =    DNS statuses    ${AUTOMX_ID}
    Should Be True    ${dns}[managed]
    Should Be Equal    ${dns}[zone]    ${MAIL_DOMAIN}
    ${values} =    Evaluate    sorted(set($statuses.values()))
    Should Be Equal    ${values}    ${{ ['not_permitted'] }}

Check that a rule without SRV leaves SRV not permitted
    # Found on a user's node: a rule covering only some records (DESIGN.md 5.3.6)
    Run action    module/${DNSHELPER_ID}/set-policy
    ...    {"rules":[{"caller":"module/${AUTOMX_ID}","zones":["${MAIL_DOMAIN}"],"access":"write","names":["autoconfig","autodiscover","_autodiscover._tcp"],"types":["CNAME"]}]}
    ${statuses}    ${dns} =    DNS statuses    ${AUTOMX_ID}
    Should Be Equal    ${statuses}[autoconfig.${MAIL_DOMAIN}]    missing
    Should Be Equal    ${statuses}[autodiscover.${MAIL_DOMAIN}]    missing
    Should Be Equal    ${statuses}[_autodiscover._tcp.${MAIL_DOMAIN}]    not_permitted
    # dnshelper refuses a whole request if any record is not covered, so
    # the SRV record is left out of it
    ${out} =    Run action    module/${AUTOMX_ID}/apply-dns
    ...    {"domain":"${MAIL_DOMAIN}","action":"create","dry_run":true}
    ${added} =    Evaluate    sorted(r['type'] for r in $out['changes']['add'])
    Should Be Equal    ${added}    ${{ ['CNAME', 'CNAME'] }}

Check that the records are missing once automx has a rule
    # The rule DESIGN.md 5.3.6 asks the administrator to add, plus type A to
    # delete the conflicting record seeded below.
    Run action    module/${DNSHELPER_ID}/set-policy
    ...    {"rules":[{"caller":"module/${AUTOMX_ID}","zones":["${MAIL_DOMAIN}"],"access":"write","names":["autoconfig","autodiscover","_autodiscover._tcp"],"types":["CNAME","SRV","A"]}]}
    ${statuses}    ${dns} =    DNS statuses    ${AUTOMX_ID}
    ${values} =    Evaluate    sorted(set($statuses.values()))
    Should Be Equal    ${values}    ${{ ['missing'] }}

Check that a record of another type is a conflict
    # as dnshelper's administrator, who is not restricted by the policy
    Run action    module/${DNSHELPER_ID}/append-records
    ...    {"zone":"${MAIL_DOMAIN}","records":[{"name":"autoconfig","type":"A","data":"192.0.2.10"}]}
    ${statuses}    ${dns} =    DNS statuses    ${AUTOMX_ID}
    Should Be Equal    ${statuses}[autoconfig.${MAIL_DOMAIN}]    conflict
    Should Be Equal    ${statuses}[autodiscover.${MAIL_DOMAIN}]    missing

Check that a dry run changes nothing
    ${out} =    Run action    module/${AUTOMX_ID}/apply-dns
    ...    {"domain":"${MAIL_DOMAIN}","action":"overwrite","dry_run":true}
    Should Be True    ${out}[dry_run]
    ${removed} =    Evaluate    [r['type'] for r in $out['changes']['remove']]
    Should Contain    ${removed}    A
    ${added} =    Evaluate    sorted(r['type'] for r in $out['changes']['add'])
    Should Be Equal    ${added}    ${{ ['CNAME', 'CNAME', 'SRV'] }}
    ${statuses}    ${dns} =    DNS statuses    ${AUTOMX_ID}
    Should Be Equal    ${statuses}[autoconfig.${MAIL_DOMAIN}]    conflict

Check that overwriting creates the records and the routes
    Run action    module/${AUTOMX_ID}/apply-dns
    ...    {"domain":"${MAIL_DOMAIN}","action":"overwrite","dry_run":false}
    # check-dns creates the routes of a domain whose DNS has become ready (DESIGN.md 5.6)
    ${statuses}    ${dns} =    DNS statuses    ${AUTOMX_ID}
    ${values} =    Evaluate    sorted(set($statuses.values()))
    Should Be Equal    ${values}    ${{ ['ok'] }}
    ${entry} =    Domain entry    ${AUTOMX_ID}
    Should Be Equal    ${entry}[route_status]    configured
    ${exists} =    Traefik route exists    ${AUTOMX_ID}-autoconfig-${MAIL_DOMAIN}-0
    Should Be True    ${exists}
    ${exists} =    Traefik route exists    ${AUTOMX_ID}-autodiscover-${MAIL_DOMAIN}-0
    Should Be True    ${exists}

Check the routes through Traefik
    # Only automx's own paths are routed (DESIGN.md 3.4): each answers, and
    # anything else on the same host does not reach automx.
    ${host} =    Set Variable    autoconfig.${MAIL_DOMAIN}
    FOR    ${path}    IN
    ...    /mail/config-v1.1.xml?emailaddress=${TEST_LOGIN}@${MAIL_DOMAIN}
    ...    /.well-known/autoconfig/mail/config-v1.1.xml?emailaddress=${TEST_LOGIN}@${MAIL_DOMAIN}
    ...    /mobileconfig    /mobileconfig.css    /mobileconfig.js
        ${status} =    Status through Traefik    ${host}    ${path}
        Should Be Equal    ${status}    200    ${host}${path} answered ${status}
    END
    ${status} =    Status through Traefik    ${host}    /health/ready
    Should Be Equal    ${status}    404
    ${fqdn} =    Node FQDN
    FOR    ${host}    IN    autodiscover.${MAIL_DOMAIN}    ${fqdn}
        FOR    ${path}    IN    /autodiscover/autodiscover.xml    /Autodiscover/Autodiscover.xml
            ${body} =    Autodiscover    ${AUTOMX_ID}    ${TEST_LOGIN}@${MAIL_DOMAIN}
            ...    path=${path}    host=${host}
            # the response's elements may carry a namespace prefix
            Should Contain    ${body}    LoginName>${TEST_LOGIN}</
        END
    END

Check that profiles are signed with the service host's certificate
    # A throwaway self-signed certificate for the node's FQDN, the service
    # host. Traefik checks an upload's chain unless told otherwise; the
    # setting is read from its environment at each action.
    ${traefik} =    Traefik ID
    ${fqdn} =    Node FQDN
    Run action    module/${AUTOMX_ID}/configure-module    {"sign_profiles":true}
    ${config} =    Run action    module/${AUTOMX_ID}/get-configuration    {}
    Should Not Be Equal    ${config}[signing][problem]    ${None}
    ${rc} =    Execute Command
    ...    runagent -m ${traefik} sh -c 'echo UPLOAD_CERTIFICATE_VERIFY_TYPE=selfsign >> environment' && openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj /CN=${fqdn} -addext subjectAltName=DNS:${fqdn} -addext keyUsage=critical,digitalSignature,keyCertSign -keyout /root/automx-ci.key -out /root/automx-ci.crt
    ...    return_rc=True  return_stdout=False
    Should Be Equal As Integers    ${rc}    0
    ${cert} =    Execute Command    base64 -w0 /root/automx-ci.crt
    ${key} =    Execute Command    base64 -w0 /root/automx-ci.key
    Run action    module/${traefik}/upload-certificate    {"certFile":"${cert}","keyFile":"${key}"}
    # certificate-changed re-renders automx (DESIGN.md 2, signing notes)
    Wait Until Keyword Succeeds    3 min    10 s
    ...    Signing should use the custom certificate    ${AUTOMX_ID}
    ${config} =    Run action    module/${AUTOMX_ID}/get-configuration    {}
    Should Be Equal    ${config}[signing][host]    ${fqdn}
    Should Be Equal    ${config}[signing][trusted]    ${False}
    # The status is written when the configuration is rendered, before
    # automx has restarted with it: retry until a signed profile comes back
    Wait Until Keyword Succeeds    1 min    5 s
    ...    Profile should be signed by the test certificate    ${AUTOMX_ID}
    [Teardown]    Remove the test certificate

Check that turning signing off serves unsigned profiles
    Run action    module/${AUTOMX_ID}/configure-module    {"sign_profiles":false}
    ${config} =    Run action    module/${AUTOMX_ID}/get-configuration    {}
    Should Be Equal    ${config}[signing]    ${None}
    Apple profile    ${AUTOMX_ID}    ${TEST_LOGIN}@${MAIL_DOMAIN}
    ${profile} =    Execute Command    head -c 200 /root/automx-ci-profile
    Should Contain    ${profile}    <?xml

Take screenshots of the pages
    [Tags]    ui
    Import Library    Browser
    New Browser    chromium    headless=True
    New Context    ignoreHTTPSErrors=True
    Login to cluster-admin
    Open page    ${AUTOMX_ID}    status    Status    1._Status
    Open page    ${AUTOMX_ID}    domains    Domains    2._Domains
    Open page    ${AUTOMX_ID}    settings    Settings    3._Settings
    Open page    ${AUTOMX_ID}    about    About    4._About
    Close Browser

Check that disabling removes the routes and the records
    Run action    module/${AUTOMX_ID}/set-domains
    ...    {"domains":{"${MAIL_DOMAIN}":{"enabled":false,"remove_dns":true}}}
    ${exists} =    Traefik route exists    ${AUTOMX_ID}-autoconfig-${MAIL_DOMAIN}-0
    Should Not Be True    ${exists}
    ${statuses}    ${dns} =    DNS statuses    ${AUTOMX_ID}
    ${values} =    Evaluate    sorted(set($statuses.values()))
    Should Be Equal    ${values}    ${{ ['missing'] }}

Remove automx
    # 30__integration installs its own instance, and refuses to run beside another
    ${rc} =    Execute Command    remove-module --no-preserve ${AUTOMX_ID}
    ...    return_rc=True  return_stdout=False
    Should Be Equal As Integers    ${rc}    0

*** Keywords ***
Profile should be signed by the test certificate
    [Arguments]    ${module_id}
    Apple profile    ${module_id}    ${TEST_LOGIN}@${MAIL_DOMAIN}
    ${signer}  ${rc} =    Execute Command
    ...    openssl cms -verify -noverify -inform DER -in /root/automx-ci-profile -out /dev/null -signer /dev/stdout
    ...    return_rc=True
    Should Be Equal As Integers    ${rc}    0    the profile is not a CMS signature: ${signer}
    ${expected} =    Execute Command    openssl x509 -noout -fingerprint -sha256 -in /root/automx-ci.crt
    ${actual} =    Execute Command    echo '${signer}' | openssl x509 -noout -fingerprint -sha256
    Should Be Equal    ${actual}    ${expected}

Remove the test certificate
    ${traefik} =    Traefik ID
    ${list} =    Run action    module/${traefik}/list-certificates    {}
    ${paths} =    Evaluate    [c['path'] for c in $list['certificates'] if c['type'] == 'custom' and c['path']]
    FOR    ${path}    IN    @{paths}
        Run action    module/${traefik}/delete-certificate    {"type":"custom","path":"${path}"}
    END
    Execute Command    runagent -m ${traefik} sed -i '/^UPLOAD_CERTIFICATE_VERIFY_TYPE=/d' environment
    Execute Command    rm -f /root/automx-ci.crt /root/automx-ci.key
