#!/usr/bin/env python3
"""Tests for fleet_auth: TOTP, session cookie, otpauth URI."""
import base64
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from utils import fleet_auth


class TestTotp(unittest.TestCase):
    # RFC 6238 Appendix B test vector (secret = "12345678901234567890")
    RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"

    def test_rfc_vectors(self):
        self.assertEqual(fleet_auth.totp_code(self.RFC_SECRET, 59, digits=8), "94287082")
        self.assertEqual(fleet_auth.totp_code(self.RFC_SECRET, 1111111109, digits=8), "07081804")

    def test_verify_accepts_current_code(self):
        secret = fleet_auth.generate_secret()
        code = fleet_auth.totp_code(secret, for_time=1_700_000_000)
        self.assertTrue(fleet_auth.verify_totp(secret, code, for_time=1_700_000_000))

    def test_verify_accepts_neighbour_window(self):
        secret = fleet_auth.generate_secret()
        code = fleet_auth.totp_code(secret, for_time=1_700_000_000)
        self.assertTrue(fleet_auth.verify_totp(secret, code, for_time=1_700_000_025))

    def test_verify_rejects_wrong_code(self):
        secret = fleet_auth.generate_secret()
        self.assertFalse(fleet_auth.verify_totp(secret, "000000", for_time=1_700_000_000))

    def test_verify_rejects_garbage_secret(self):
        self.assertFalse(fleet_auth.verify_totp("!!!not-base32!!!", "123456"))

    def test_code_is_six_digits(self):
        secret = fleet_auth.generate_secret()
        code = fleet_auth.totp_code(secret)
        self.assertEqual(len(code), 6)
        self.assertTrue(code.isdigit())

    def test_generated_secret_is_valid_base32(self):
        secret = fleet_auth.generate_secret()
        raw = fleet_auth._decode_secret(secret)
        self.assertEqual(len(raw), 20)


class TestSession(unittest.TestCase):
    def test_cookie_round_trip(self):
        secret = fleet_auth.generate_secret()
        token = fleet_auth.make_session(secret, now=1000)
        self.assertTrue(fleet_auth.verify_session(secret, token, now=1001))

    def test_cookie_rejects_tamper(self):
        secret = fleet_auth.generate_secret()
        token = fleet_auth.make_session(secret, now=1000)
        self.assertFalse(fleet_auth.verify_session(secret, token + "x", now=1001))
        self.assertFalse(fleet_auth.verify_session(secret, token, now=1000 + fleet_auth.SESSION_TTL + 1))

    def test_cookie_rejects_other_secret(self):
        a, b = fleet_auth.generate_secret(), fleet_auth.generate_secret()
        token = fleet_auth.make_session(a, now=1000)
        self.assertFalse(fleet_auth.verify_session(b, token, now=1001))

    def test_cookie_valid_only_with_secret(self):
        cfg = {"totp_secret": ""}
        self.assertFalse(fleet_auth.cookie_valid(cfg, {}))

    def test_parse_cookies(self):
        self.assertEqual(
            fleet_auth.parse_cookies("a=1; fleet_session=v1.2.3; b=2"),
            {"a": "1", "fleet_session": "v1.2.3", "b": "2"},
        )


class TestUri(unittest.TestCase):
    def test_uri_shape(self):
        uri = fleet_auth.otpauth_uri("JBSWY3DPEHPK3PXP")
        self.assertTrue(uri.startswith("otpauth://totp/"))
        self.assertIn("secret=JBSWY3DPEHPK3PXP", uri)
        self.assertIn("issuer=", uri)
        self.assertIn("digits=6", uri)
        self.assertIn("period=30", uri)

    def test_uri_quotes_issuer(self):
        uri = fleet_auth.otpauth_uri("JBSWY3DPEHPK3PXP", issuer="ductn fleet")
        self.assertIn("ductn%20fleet", uri)
        self.assertNotIn(" ", uri)


if __name__ == "__main__":
    unittest.main()


class TestAgentToken(unittest.TestCase):
    def test_agent_token_uutien_explicit(self):
        cfg = {"agent_token": "a", "token": "t", "totp_secret": "JBSWY3DPEHPK3PXP"}
        self.assertEqual(fleet_auth.agent_token(cfg), "a")

    def test_agent_token_dung_token_khi_khong_co_agent_token(self):
        cfg = {"agent_token": "", "token": "t", "totp_secret": "JBSWY3DPEHPK3PXP"}
        self.assertEqual(fleet_auth.agent_token(cfg), "t")

    def test_agent_token_suy_tu_totp_secret(self):
        cfg = {"agent_token": "", "token": "", "totp_secret": "JBSWY3DPEHPK3PXP"}
        self.assertEqual(
            fleet_auth.agent_token(cfg),
            fleet_auth.peer_token("JBSWY3DPEHPK3PXP"),
        )

    def test_agent_tokens_giu_ky_luat_tach_token(self):
        cfg = {"agent_token": "a", "token": "t", "totp_secret": "JBSWY3DPEHPK3PXP"}
        tokens = fleet_auth.agent_tokens(cfg)
        self.assertIn("a", tokens)
        self.assertNotIn("t", tokens)
        self.assertIn(fleet_auth.peer_token("JBSWY3DPEHPK3PXP"), tokens)

    def test_peer_token_on_dinh_giua_cac_may(self):
        secret = fleet_auth.generate_secret()
        self.assertEqual(fleet_auth.peer_token(secret), fleet_auth.peer_token(secret.upper()))
