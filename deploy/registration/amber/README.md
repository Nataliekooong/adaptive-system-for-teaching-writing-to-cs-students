# Amber SAML registration artifacts

These public files were prepared from an SP key pair generated on Amber on 2026-12-06:

- `sp-metadata.xml`: XML attachment for the SAML registration request.
- `sp-cert.pem`: public SP certificate, also embedded in the metadata.
- `registration.json`: protocol, URLs, and pending deployment status.

The private key stays on Amber at
`/home/wangg97/writing-tutor-deployment/deploy/generated/sp-private-key.pem` (mode 0600).
The certificate expires on 2027-12-06 at 21:37:15 UTC. Coordinate renewal with the university before expiry.

| Request field | Value |
|---|---|
| Protocol | SAML 2.0 |
| Entity ID | `https://amber.cas.mcmaster.ca` |
| Redirect URI / Reply URL / ACS | `https://amber.cas.mcmaster.ca/mellon/postResponse` |
| ACS binding | SAML 2.0 HTTP-POST |
| Intended SP metadata URL | `https://amber.cas.mcmaster.ca/mellon/metadata` |
| SAML logout endpoint | `https://amber.cas.mcmaster.ca/mellon/logout` |

The public HTTPS endpoints are not live yet. Submit the XML attachment while arranging the HTTPS certificate
and IdP registration. Changing the public hostname, ACS, or certificate requires updating the metadata and
coordinating the change with the university. The loopback preparation service at
`http://127.0.0.1:8081/mellon/metadata` is only accessible on Amber and is not the registration URL.

Suggested implementation description:

> We plan to use SAML 2.0 with Apache HTTP Server and mod_auth_mellon as our SAML service provider, running
> in a Debian-based Docker container on our university-hosted RHEL 10.3 server. Apache will reverse proxy
> requests to our React/TypeScript frontend, built with Vite, and our Python FastAPI backend.
