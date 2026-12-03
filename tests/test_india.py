from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from apps.core.india import (fy_label, fy_start_year, gstin_check_char, indian_format, validate_cin,
                             validate_gstin, validate_llpin, validate_mobile, validate_pan, validate_tan)
from datetime import date


class IdentifierTests(SimpleTestCase):
    def test_pan(self):
        validate_pan("ABCPE1234F")
        validate_pan("abcpe1234f")  # case is normalised
        for bad in ("ABCPE1234", "ABCXE1234F", "1BCPE1234F", "ABCPE12345"):
            with self.assertRaises(ValidationError, msg=bad):
                validate_pan(bad)

    def test_gstin_checksum(self):
        validate_gstin("27AAPFU0939F1ZV")  # published example
        with self.assertRaises(ValidationError):
            validate_gstin("27AAPFU0939F1ZW")  # wrong check digit
        with self.assertRaises(ValidationError):
            validate_gstin("99AAPFU0939F1ZV")  # unknown state code
        first = "21ABCPE1234F1Z"
        validate_gstin(first + gstin_check_char(first))

    def test_other_ids(self):
        validate_tan("BBSA12345B")
        validate_cin("U74999OR2020PTC012345")
        validate_llpin("AAB-1234")
        validate_mobile("+91 98765 43210")
        for fn, bad in ((validate_tan, "BBSA1234B"), (validate_cin, "U7499OR2020PTC012345"),
                        (validate_llpin, "AAB1234"), (validate_mobile, "5876543210")):
            with self.assertRaises(ValidationError):
                fn(bad)

    def test_indian_format_and_fy(self):
        self.assertEqual(indian_format(341250), "3,41,250")
        self.assertEqual(indian_format(12345678.5, 2), "1,23,45,678.50")
        self.assertEqual(indian_format(-1000), "-1,000")
        self.assertEqual(fy_start_year(date(2027, 3, 31)), 2026)
        self.assertEqual(fy_start_year(date(2026, 4, 1)), 2026)
        self.assertEqual(fy_label(2026), "FY 2026-27")
