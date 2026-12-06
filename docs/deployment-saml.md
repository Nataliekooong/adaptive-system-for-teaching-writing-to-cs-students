# Apache, HTTPS, and SAML SP deployment preparation

This guide covers deployment preparation before identity-provider (IdP) details are available.
The supplied Apache templates and installation commands target Ubuntu 24.04 / Debian Apache paths.
**Amber runs RHEL 10.3, so these host installation commands must not be run on Amber as written.**
`tutor.example.edu` is an example hostname; replace it with the approved hostname.

## Deployment target: Amber

The reported application address is `http://amber.cas.mcmaster.ca:5173/`. The SSH account for the current setup
is `wangg97@amber.cas.mcmaster.ca`. The hostname is `amber.cas.mcmaster.ca`; 5173 is the current frontend port.

### Verified server preflight (2026-12-06)

Read-only SSH checks confirmed the following:

| Check | Observed result |
|---|---|
| Operating system | Red Hat Enterprise Linux 10.3 |
| Account privileges | Password-authenticated sudo allows `(ALL) ALL` |
| Docker | CLI and engine 29.10.1; accessing the engine requires sudo for this account |
| Docker Compose | v5.8.1 |
| Python / OpenSSL | Python 3.12 and OpenSSL 3.5 installed |
| Native Apache / Mellon | `httpd`, `mod_ssl`, and `mod_auth_mellon` are not installed on the RHEL host |
| Listening TCP ports | 22 and 9090; no listeners on 80, 443, 5173, 8000, or 8080 at inspection time |
| Host firewall service | FirewallD reported that it was not running; upstream filtering remains unverified |

These checks did not install software, change services, or configure HTTPS. The previous port-5173 address
was not serving a frontend at inspection time. Having no local listener does not establish whether the
university's upstream network permits inbound traffic on that port.

Red Hat removed the `mod_auth_mellon` package from RHEL 10; see the
[official RHEL 10 package changes](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/pdf/considerations_in_adopting_rhel_10/Red_Hat_Enterprise_Linux-10-Considerations_in_adopting_RHEL_10-en-US.pdf).
The Ubuntu instructions below therefore describe a different host layout, not a working native RHEL 10
Mellon installation. This packaging difference does not change the project's choice of SAML 2.0.

### Container and SP preparation completed (2026-12-06)

Apache 2.4.71 and mod_auth_mellon 0.19.1 are now installed in a Debian 13 container on Amber. The container
uses `deploy/gateway/Dockerfile` and the separate `deploy/compose.gateway-prep.yml`. Apache configuration
validation passed, and the `auth_mellon`, `ssl`, `proxy`, and `proxy_http` modules are loaded.

The preparation service binds only `127.0.0.1:8081`. Its `/mellon/metadata` endpoint returns the public SP XML
with HTTP 200 and content type `application/samlmetadata+xml`. The downloaded bytes were verified against
the generated file. This bootstrap configuration serves the XML as a static registration artifact; the
Mellon authentication endpoints are not yet configured with a university IdP.

The SP key pair and metadata were generated on Amber in
`/home/wangg97/writing-tutor-deployment/deploy/generated/`. The SP private key remains there with mode 0600.
The certificate expires on 2027-12-06 at 21:37:15 UTC. Public copies are available in
[`deploy/registration/amber/`](../deploy/registration/amber/); no SP private key was copied to the repository.

The **public HTTPS metadata URL is not live yet**. Submit the XML attachment while arranging HTTPS and IdP
registration. `deploy/compose.yml` still supplies only the application containers. The production gateway
must be connected to those containers using `backend:8000` and `frontend:80` rather than the host templates'
loopback upstreams, and must load the real HTTPS certificate and university IdP metadata. Application
identity mapping, sessions, and logout integration also remain pending.

The following values are encoded in the generated metadata, but their **public HTTPS endpoints are not yet
enabled**. They assume the university allocates this hostname's HTTPS root path to the project:

| Setting | Proposed value |
|---|---|
| Application URL | `https://amber.cas.mcmaster.ca/` |
| SAML Entity ID | `https://amber.cas.mcmaster.ca` |
| ACS / Reply URL | `https://amber.cas.mcmaster.ca/mellon/postResponse` |
| Metadata URL | `https://amber.cas.mcmaster.ca/mellon/metadata` |
| SAML logout endpoint | `https://amber.cas.mcmaster.ca/mellon/logout` |

SSH access does not imply administrator access. Confirm whether Amber is dedicated to the project or shared,
whether the project may use ports 80/443, and who manages HTTPS certificates. A shared host may require an
administrator-managed reverse proxy or a separate hostname. Generate SP metadata using the final approved
external URL if it differs from the proposed values above.

Connect from a terminal with access to the university network, using the campus VPN if required:

```bash
ssh wangg97@amber.cas.mcmaster.ca
```

Run these read-only checks after login:

```bash
hostname -f
cat /etc/os-release
id
command -v apache2ctl httpd docker openssl python3
ss -ltn | awk 'NR == 1 || $4 ~ /:(80|443|5173|8000|8080)$/'
sudo -n -l
```

These checks do not install, stop, or restart services. `sudo -n -l` lists available privileges without
prompting for a password. A password-required response does not prove that the account lacks sudo access;
confirm in an interactive terminal or ask the administrator. If `ss` is unavailable, ask the administrator
to check listening ports. Do not apply the Ubuntu installation commands until the OS is confirmed.

For a fresh deployment, copy the repository and preparation script to the server and run from its root.
Amber's SP files have already been generated; preserve them rather than generating replacement keys:

```bash
APP_DOMAIN=amber.cas.mcmaster.ca
python3 scripts/prepare_deployment.py --domain "$APP_DOMAIN"
```

This keeps the SP private key on the server. For this deployment, replace `APP_DOMAIN=tutor.example.edu`
below with `APP_DOMAIN=amber.cas.mcmaster.ca`.

To reproduce the local-only preparation gateway after generating SP files:

```bash
sudo docker compose --progress plain -f deploy/compose.gateway-prep.yml up -d --build
sudo docker compose -f deploy/compose.gateway-prep.yml exec -T gateway apache2ctl -t
curl --fail http://127.0.0.1:8081/mellon/metadata
```

Stop it with `sudo docker compose -f deploy/compose.gateway-prep.yml down`. This does not delete SP files.

## Ubuntu host reference architecture

```text
Browser --HTTPS:443--> Host Apache + mod_auth_mellon
                         |-- /mellon/*   SAML protocol endpoints
                         |-- /sso/check  SAML login verification page
                         |-- /api/*  --> 127.0.0.1:8000 --> FastAPI container --> PostgreSQL
                         `-- /*      --> 127.0.0.1:8080 --> React static frontend container
```

The frontend container uses Apache httpd to serve the output of `vite build`, including deep links handled by
React Router. The host Apache instance handles the public hostname, HTTPS, SAML, and reverse proxying.
Frontend and backend ports bind only to the host loopback address; PostgreSQL publishes no host port.
`deploy/compose.yml` is standalone: do not combine it with the development `docker-compose.yml`.
The existing `npm run dev` workflow remains available.

**Scope: SP preparation; application account login is still pending.** Only `/sso/check` requires SAML login
after the Mellon configuration is loaded. React and FastAPI still use the existing local password and bearer
token flow. Trusted identity forwarding, stable user mapping, sessions, and logout integration are required
before opening the application to students. Deployment disables demo account seeding (`SEED=0`), so a new
database has no application login accounts. Use `/api/health` and the frontend login page to verify proxying.

## Checks available before deployment

Run from the repository root without a hostname or IdP connection:

```bash
python3 scripts/prepare_deployment.py --help
python3 -m unittest discover -s scripts -p 'test_prepare_deployment.py' -v
npm --prefix src/frontend run typecheck
npm --prefix src/frontend run build
```

Generator tests require OpenSSL and create test keys in temporary directories that are cleaned up afterward.
On Windows, use the project's virtual-environment Python and set `TEST_OPENSSL` to the OpenSSL executable.
Use `--openssl` to specify that executable when running the generator itself. These checks do not install
Apache or verify the target server's Apache configuration or university SAML login.

## Install server dependencies (Ubuntu 24.04 only)

Run the following on the Ubuntu 24.04 server after confirming permissions:

```bash
sudo apt update
sudo apt install apache2 libapache2-mod-auth-mellon openssl python3 certbot docker.io docker-compose-v2
sudo a2enmod ssl headers proxy proxy_http auth_mellon alias authz_user dir
sudo systemctl enable --now apache2 docker
```

Ask the DNS administrator to point the approved hostname's A record to the server. Any AAAA record must also
point to reachable IPv6 infrastructure. Host and upstream firewalls must allow inbound ports 80/443.
Preserve SSH access according to university policy. Application ports 8000/8080 and database port 5432 do not
need public exposure. Confirm that another service is not already using ports 80/443.

## Generate the Entity ID, ACS, certificate, and metadata

After the final test hostname is approved, run on the server; this step needs no IdP details or network access:

```bash
APP_DOMAIN=tutor.example.edu
python3 scripts/prepare_deployment.py --domain "$APP_DOMAIN"
```

The script uses the Python standard library and OpenSSL to generate a 3072-bit RSA key and a SHA-256
self-signed SAML certificate valid for 365 days. Files are written to the Git-ignored `deploy/generated/`:

| File | Purpose |
|---|---|
| `sp-private-key.pem` | SP private key; keep on the server and never submit or share it |
| `sp-cert.pem` | Public SP certificate for the university |
| `sp-metadata.xml` | SP metadata containing the public certificate, Entity ID, ACS, and logout endpoint |
| `registration.json` | Protocol and URLs for the registration request |
| `apache-http.conf` | HTTP and ACME challenge configuration |
| `apache-https.conf` | HTTPS and reverse proxy configuration |
| `apache-mellon.conf` | SP configuration to enable after receiving IdP metadata |
| `application.env` | Hostname and random database password; never commit or share |

The default Entity ID is `https://<hostname>` and the ACS is `https://<hostname>/mellon/postResponse`, using
SAML 2.0 HTTP-POST binding. Metadata is published at `https://<hostname>/mellon/metadata` after configuration.
These URLs are not automatically reachable when files are generated. The Entity ID and ACS must exactly
match the metadata registered with the university.

The generator refuses to overwrite existing output to prevent accidental key or database-password rotation.
Preserve the existing keys and `application.env` when updating a deployment; apply template changes to the
existing Apache configuration. Use separate hostnames, Entity IDs, keys, and databases for test and production.
For a new environment, use `--output` with a new private directory and adjust subsequent paths accordingly.

SAML and HTTPS certificates serve separate purposes. The self-signed SAML certificate establishes trust
through metadata registration; it does not replace a browser-trusted HTTPS certificate. Coordinate SP
certificate and metadata renewal with the university before expiry, and account for IdP certificate rotation.

## Start the frontend, backend, and PostgreSQL

```bash
sudo docker compose --env-file deploy/generated/application.env -f deploy/compose.yml config --quiet
sudo docker compose --env-file deploy/generated/application.env -f deploy/compose.yml up -d --build
curl --fail http://127.0.0.1:8000/api/health
curl --fail --output /dev/null http://127.0.0.1:8080/login
```

The first command validates configuration without printing the database password. Record deployed image
digests and update images according to the university's maintenance policy. PostgreSQL uses a dedicated
Docker volume. Do not use `down -v` on a deployment containing data. Changing the password in the environment
file does not automatically update credentials in an existing PostgreSQL volume.

## Configure the hostname and HTTPS

Enable only the HTTP site first so that certificate validation can reach the hostname:

```bash
sudo install -d -m 755 /var/www/letsencrypt
sudo install -m 644 deploy/generated/apache-http.conf /etc/apache2/sites-available/writing-tutor-http.conf
sudo a2ensite writing-tutor-http
sudo apache2ctl configtest
sudo systemctl reload apache2
```

HTTP requests redirect to HTTPS except under `/.well-known/acme-challenge/`; HTTPS is not enabled yet.
When DNS is correct, port 80 is publicly reachable, and the university permits Let's Encrypt, run:

```bash
sudo certbot certonly --webroot -w /var/www/letsencrypt -d "$APP_DOMAIN"
```

Follow Certbot's prompts for the administrator email and other required information. If the university
provides HTTPS certificates, skip Certbot issuance and update `SSLCertificateFile` and `SSLCertificateKeyFile`
in `apache-https.conf` to their actual paths.

Enable HTTPS once the certificate is available:

```bash
sudo install -m 644 deploy/generated/apache-https.conf /etc/apache2/sites-available/writing-tutor-https.conf
sudo a2ensite writing-tutor-https
sudo apache2ctl configtest
sudo systemctl reload apache2
curl --fail "https://$APP_DOMAIN/api/health"
curl --fail --output /dev/null "https://$APP_DOMAIN/login"
```

Run reload only after `apache2ctl configtest` succeeds. Verify the public URL from a separate machine,
including a `/login` page refresh, API health, and HTTP-to-HTTPS redirection. Reverse proxy verification does
not require enabling Mellon yet.

When using Certbot, install the renewal reload hook and verify automated renewal:

```bash
sudo install -d -m 755 /etc/letsencrypt/renewal-hooks/deploy
sudo install -m 755 deploy/renew-apache.sh /etc/letsencrypt/renewal-hooks/deploy/writing-tutor-reload
sudo systemctl enable --now certbot.timer
sudo certbot renew --dry-run
```

If HTTP-01 validation is unavailable on the university network, agree on DNS-01 or university-issued
certificates with the administrator.

## Submit the SSO request

Suggested implementation description for Amber:

> We plan to use SAML 2.0 with Apache HTTP Server and mod_auth_mellon as our SAML service provider, running
> in a Debian-based Docker container on our university-hosted RHEL 10.3 server. Apache will reverse proxy
> requests to our React/TypeScript frontend, built with Vite, and our Python FastAPI backend.

For the request, use the public [SP metadata XML](../deploy/registration/amber/sp-metadata.xml).
The SAML Redirect URI / Reply URL is the ACS URL, `https://amber.cas.mcmaster.ca/mellon/postResponse`.
The intended metadata URL is `https://amber.cas.mcmaster.ca/mellon/metadata`, pending HTTPS deployment.

Specify **SAML 2.0**. Copy the Entity ID, ACS/Reply URL, metadata URL, and logout endpoint from
`registration.json`. Submit `sp-metadata.xml` and, if requested, `sp-cert.pem`. The XML file can be submitted
before Mellon is enabled; the metadata URL will not be available at that stage.

Request the test IdP metadata XML/URL and confirm the stable user identifier/NameID, required attributes,
signature and encryption requirements, test users, and Single Logout support. The generated metadata does
not declare a NameID format; align it with the university's confirmed contract. Use an agreed stable
identifier for user mapping rather than assuming an email address or transient NameID is suitable.
Coordinate any later Entity ID, ACS, or certificate changes with the university's registration team.

## Enable Mellon after receiving IdP metadata

Obtain `idp-metadata.xml` through the university's confirmed channel and verify the IdP Entity ID, SSO URL,
and signing certificate. Use the university's actual configuration, then run on the server:

```bash
sudo install -d -m 700 /etc/apache2/writing-tutor
sudo install -m 600 deploy/generated/sp-private-key.pem /etc/apache2/writing-tutor/sp-private-key.pem
sudo install -m 644 deploy/generated/sp-cert.pem /etc/apache2/writing-tutor/sp-cert.pem
sudo install -m 644 deploy/generated/sp-metadata.xml /etc/apache2/writing-tutor/sp-metadata.xml
sudo install -m 644 /path/to/verified/idp-metadata.xml /etc/apache2/writing-tutor/idp-metadata.xml
sudo install -d -m 755 /var/www/writing-tutor-sso
sudo install -m 644 deploy/sso-check.html /var/www/writing-tutor-sso/check.html
sudo install -m 600 deploy/generated/apache-mellon.conf /etc/apache2/writing-tutor/mellon.conf
sudo apache2ctl configtest
sudo systemctl reload apache2
curl --fail "https://$APP_DOMAIN/mellon/metadata"
```

The Apache parent process starts as root and reads configuration and keys. Preserve private-key permissions
while troubleshooting. Mellon endpoints must be handled locally by Apache, before the catch-all frontend proxy.

After the university confirms registration, open `https://<hostname>/sso/check` in a private browser window.
Expect a university login redirect, a SAML response posted to the ACS, verification by Apache/Mellon, and the
success page. `MellonSecureCookie On` and `MellonCookieSameSite None` configure secure cookies for cross-site
SAML POSTs. The page does not display assertions, identity attributes, or personal information.

`/mellon/logout` is the protocol endpoint; test Single Logout with the university. It does not automatically
clear the application's existing bearer token. A successful SP check also does not establish a React/FastAPI
application session. After application integration, test account mapping, student/instructor permissions,
session expiry, and the complete logout flow.

## Official references

- [Apache reverse proxy](https://httpd.apache.org/docs/2.4/howto/reverse_proxy.html)
- [mod_auth_mellon configuration](https://github.com/latchset/mod_auth_mellon)
- [Mellon's metadata generation script](https://github.com/latchset/mod_auth_mellon/blob/main/mellon_create_metadata.sh)
- [Certbot webroot validation and renewal](https://eff-certbot.readthedocs.io/en/stable/using.html)
- [McMaster SSO registration requirements](https://informationsecurity.mcmaster.ca/macid-authentication-options-at-mcmaster-university/)
- [RHEL 10 package changes, including removal of mod_auth_mellon](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/pdf/considerations_in_adopting_rhel_10/Red_Hat_Enterprise_Linux-10-Considerations_in_adopting_RHEL_10-en-US.pdf)
