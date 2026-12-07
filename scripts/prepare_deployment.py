"""Prepare host-specific Apache config and SAML SP metadata (Python stdlib + OpenSSL).

Does not contact an IdP, install software, issue HTTPS certificates, or deploy.
Run on the intended Linux server to keep its SAML private key there.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
MD = "urn:oasis:names:tc:SAML:2.0:metadata"
DS = "http://www.w3.org/2000/09/xmldsig#"
BINDING = "urn:oasis:names:tc:SAML:2.0:bindings:"


def validate_domain(value: str) -> str:
    domain = value.lower()
    labels = domain.split(".")
    if (
        len(domain) > 253
        or len(labels) < 2
        or all(label.isdigit() for label in labels)
        or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
    ):
        raise ValueError("Use a DNS hostname only, e.g. tutor.example.edu (no scheme, path, port, or wildcard).")
    return domain


def write_text(path: Path, value: str, mode: int = 0o600) -> None:
    # Exclusive creation prevents accidental replacement of credentials.
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(value)


def metadata_xml(entity_id: str, endpoint: str, certificate: str) -> str:
    ET.register_namespace("", MD)
    ET.register_namespace("ds", DS)
    root = ET.Element(f"{{{MD}}}EntityDescriptor", entityID=entity_id)
    sp = ET.SubElement(root, f"{{{MD}}}SPSSODescriptor", {
        "protocolSupportEnumeration": "urn:oasis:names:tc:SAML:2.0:protocol",
        "AuthnRequestsSigned": "true",
    })
    public_key = "".join(line.strip() for line in certificate.splitlines() if not line.startswith("-----"))
    for purpose in ("signing", "encryption"):
        key = ET.SubElement(sp, f"{{{MD}}}KeyDescriptor", use=purpose)
        info = ET.SubElement(key, f"{{{DS}}}KeyInfo")
        data = ET.SubElement(info, f"{{{DS}}}X509Data")
        ET.SubElement(data, f"{{{DS}}}X509Certificate").text = public_key
    ET.SubElement(sp, f"{{{MD}}}SingleLogoutService", {
        "Binding": BINDING + "HTTP-Redirect", "Location": endpoint + "/logout",
    })
    ET.SubElement(sp, f"{{{MD}}}AssertionConsumerService", {
        "Binding": BINDING + "HTTP-POST", "Location": endpoint + "/postResponse", "index": "0",
    })
    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def prepare(domain: str, output: Path, openssl: str = "openssl") -> dict[str, str]:
    domain = validate_domain(domain)
    executable = shutil.which(openssl)
    if executable is None:
        raise ValueError("OpenSSL is required. Install it or supply --openssl /path/to/openssl.")
    if output.exists():
        raise ValueError("Output already exists; refusing to overwrite keys or database credentials. Use a new directory.")
    output.mkdir(parents=True, mode=0o700)
    # Every generated secret inherits a restrictive mode on Unix.
    key = output / "sp-private-key.pem"
    write_text(key, "")
    cert = output / "sp-cert.pem"
    with tempfile.TemporaryDirectory(prefix="saml-openssl-") as temporary:
        config = Path(temporary) / "openssl.cnf"
        write_text(config, f"[req]\ndistinguished_name=dn\nprompt=no\n[dn]\nCN={domain}\n")
        subprocess.run([
            executable, "req", "-new", "-x509", "-newkey", "rsa:3072", "-sha256",
            "-nodes", "-days", "365", "-config", str(config),
            "-keyout", str(key), "-out", str(cert),
        ], check=True, capture_output=True, text=True)
    key.chmod(0o600)
    cert.chmod(0o644)
    base = f"https://{domain}"
    values = {
        "protocol": "SAML 2.0",
        "entity_id": base,
        "acs_url": base + "/mellon/postResponse",
        "acs_binding": BINDING + "HTTP-POST",
        "metadata_url": base + "/mellon/metadata",
        "logout_url": base + "/mellon/logout",
        "test_login_url": base + "/sso/check",
    }
    write_text(output / "sp-metadata.xml", metadata_xml(base, base + "/mellon", cert.read_text()), 0o644)
    write_text(output / "registration.json", json.dumps(values, indent=2) + "\n", 0o644)
    for name in ("http", "https", "mellon"):
        template = (ROOT / "deploy" / "apache" / f"{name}.conf.in").read_text(encoding="utf-8")
        write_text(output / f"apache-{name}.conf", template.replace("@@DOMAIN@@", domain))
    write_text(output / "application.env", f"APP_DOMAIN={domain}\nPOSTGRES_PASSWORD={secrets.token_hex(32)}\n")
    return values


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain", required=True, help="The approved DNS hostname, without https://")
    parser.add_argument("--output", type=Path, default=ROOT / "deploy" / "generated")
    parser.add_argument("--openssl", default="openssl", help="OpenSSL executable name or path")
    args = parser.parse_args()
    try:
        values = prepare(args.domain, args.output, args.openssl)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Preparation failed: {error}\n")
    print(json.dumps(values, indent=2))
    print(f"Files written to {args.output.resolve()}")
    print("These URLs become reachable only after DNS, HTTPS, Apache, and IdP configuration.")
    print("Share sp-metadata.xml and sp-cert.pem; keep sp-private-key.pem and application.env private.")
    print("The SP certificate expires in 365 days; coordinate renewal with IT before it expires.")


if __name__ == "__main__":
    main()
