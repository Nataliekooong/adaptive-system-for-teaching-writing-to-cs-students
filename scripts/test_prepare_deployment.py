"""Verify generated SAML material using the actual OpenSSL executable."""
import base64
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

from prepare_deployment import DS, MD, prepare, validate_domain

OPENSSL = os.getenv("TEST_OPENSSL") or shutil.which("openssl")


class DomainTests(unittest.TestCase):
    def test_rejects_urls_and_configuration_injection(self):
        for value in (
            "https://tutor.example.edu", "tutor.example.edu/path", "localhost",
            "127.0.0.1", "*.example.edu", "tutor.example.edu:443",
            "tutor.example.edu\nRequire all granted", "bad_name.example.edu",
            "-bad.example.edu", "bad-.example.edu", "a" * 64 + ".example.edu",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_domain(value)
        self.assertEqual(validate_domain("Tutor.Example.edu"), "tutor.example.edu")


@unittest.skipUnless(OPENSSL, "Set TEST_OPENSSL to an OpenSSL executable")
class GeneratedMaterialTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="test-saml-")
        self.addCleanup(self.temporary.cleanup)
        self.output = Path(self.temporary.name) / "generated"
        self.values = prepare("tutor.example.edu", self.output, OPENSSL)

    def openssl(self, *args):
        return subprocess.check_output([OPENSSL, *map(str, args)])

    def test_certificate_matches_private_key_and_metadata(self):
        key = self.output / "sp-private-key.pem"
        cert = self.output / "sp-cert.pem"
        self.assertEqual(
            self.openssl("pkey", "-in", key, "-pubout"),
            self.openssl("x509", "-in", cert, "-pubkey", "-noout"),
        )
        root = ET.parse(self.output / "sp-metadata.xml").getroot()
        certificates = root.findall(f".//{{{DS}}}X509Certificate")
        self.assertEqual(len(certificates), 2)
        der = self.openssl("x509", "-in", cert, "-outform", "DER")
        for certificate in certificates:
            self.assertEqual(base64.b64decode(certificate.text, validate=True), der)
        self.assertNotIn("PRIVATE KEY", (self.output / "sp-metadata.xml").read_text())
        if os.name != "nt":
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)
            self.assertEqual((self.output / "application.env").stat().st_mode & 0o777, 0o600)

    def test_registration_agrees_with_metadata(self):
        root = ET.parse(self.output / "sp-metadata.xml").getroot()
        self.assertEqual(root.attrib["entityID"], self.values["entity_id"])
        sp = root.find(f"{{{MD}}}SPSSODescriptor")
        acs = sp.find(f"{{{MD}}}AssertionConsumerService")
        self.assertEqual(acs.attrib["Location"], self.values["acs_url"])
        self.assertEqual(acs.attrib["Binding"], self.values["acs_binding"])
        self.assertEqual(sp.find(f"{{{MD}}}SingleLogoutService").attrib["Location"], self.values["logout_url"])

    def test_existing_credentials_are_never_overwritten(self):
        previous = (self.output / "sp-private-key.pem").read_bytes()
        with self.assertRaisesRegex(ValueError, "refusing to overwrite"):
            prepare("different.example.edu", self.output, OPENSSL)
        self.assertEqual((self.output / "sp-private-key.pem").read_bytes(), previous)

    def test_database_password_is_random_and_url_safe(self):
        another = Path(self.temporary.name) / "another"
        prepare("tutor.example.edu", another, OPENSSL)
        first = (self.output / "application.env").read_text().split("POSTGRES_PASSWORD=")[1].strip()
        second = (another / "application.env").read_text().split("POSTGRES_PASSWORD=")[1].strip()
        self.assertRegex(first, r"^[a-f0-9]{64}$")
        self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()
