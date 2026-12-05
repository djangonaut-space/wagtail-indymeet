"""Tests for the certificate of completion PDF."""

import datetime

from django.test import TestCase
from fontTools.ttLib import TTFont

from accounts.factories import UserFactory
from home.certificates import (
    CERTIFICATE_ASSETS_DIR,
    certificate_filename,
    certificate_name,
    generate_certificate_pdf,
)

END_DATE = datetime.date(2026, 11, 23)


class CertificateTests(TestCase):
    def test_name(self):
        user = UserFactory.build(first_name="Grace", last_name="Hopper")
        self.assertEqual(certificate_name(user), "Grace Hopper")

    def test_name_falls_back_to_username(self):
        user = UserFactory.build(first_name="", last_name="", username="ghopper")
        self.assertEqual(certificate_name(user), "ghopper")

    def test_filename(self):
        """Punctuation and spaces are dropped so the name is safe on any filesystem."""
        self.assertEqual(
            certificate_filename("Grace O'Hopper-Fernández", END_DATE),
            "DjangonautSpaceCertificate_GraceOHopperFernández_20261123.pdf",
        )

    def test_pdf(self):
        """WeasyPrint warns about any CSS, font or image it can't use, so expect none."""
        with self.assertNoLogs("weasyprint", level="WARNING"):
            pdf = generate_certificate_pdf("Grace Hopper", END_DATE)
        self.assertTrue(pdf.startswith(b"%PDF"))

    def test_fonts_cover_diacritics(self):
        """Names with diacritical marks must not fall back to a system font.

        Checks Latin-1 Supplement and Latin Extended-A letters, skipping the
        deprecated ŉ and the long s ſ that no name uses.
        """
        letters = [
            chr(code)
            for code in range(0xC0, 0x17F)
            if chr(code).isalpha() and chr(code) != "ŉ"
        ]
        fonts = sorted((CERTIFICATE_ASSETS_DIR / "fonts").glob("*.ttf"))
        self.assertEqual(len(fonts), 3)
        for path in fonts:
            cmap = TTFont(path).getBestCmap()
            with self.subTest(font=path.name):
                missing = [char for char in letters if ord(char) not in cmap]
                self.assertEqual(missing, [])
