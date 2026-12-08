"""Token minting, storage and verification."""

from __future__ import annotations

import unittest

from tests import support  # noqa: F401

from gardaneh.errors import ConfigError
from gardaneh.paths import PRIVATE_FILE_MODE
from gardaneh.secrets import (
    TOKEN_PREFIX,
    active_records,
    fingerprint,
    hash_token,
    load_token_store,
    new_token_record,
    save_token_store,
    verify_token,
)


class TokenTests(unittest.TestCase):
    def setUp(self):
        self.root = support.temp_root()
        self.addCleanup(support.cleanup, self.root)
        self.path = self.root / "tokens.json"

    def test_new_token_shape(self):
        raw, record = new_token_record("client-a")
        self.assertTrue(raw.startswith(TOKEN_PREFIX))
        self.assertGreaterEqual(len(raw), 40)
        self.assertNotEqual(raw, record["hash"])
        self.assertEqual(record["hash"], hash_token(raw))
        self.assertEqual(record["fingerprint"], fingerprint(raw))
        self.assertFalse(record["revoked"])
        self.assertEqual(record["label"], "client-a")

    def test_verification_is_exact(self):
        raw, record = new_token_record("client-a")
        store = {"version": 1, "tokens": [record]}
        self.assertTrue(verify_token(raw, store["tokens"]))
        self.assertFalse(verify_token(raw + "x", store["tokens"]))
        self.assertFalse(verify_token("", store["tokens"]))
        self.assertFalse(verify_token("gardaneh_unknown", store["tokens"]))

    def test_revoked_tokens_are_not_active(self):
        raw, record = new_token_record("client-a")
        revoked = dict(record, revoked=True)
        self.assertEqual(active_records({"tokens": [revoked]}), [])
        self.assertFalse(verify_token(raw, active_records({"tokens": [revoked]})))

    def test_store_is_written_private_and_round_trips(self):
        raw, record = new_token_record("client-a")
        save_token_store(self.path, {"version": 1, "tokens": [record]})
        self.assertEqual(self.path.stat().st_mode & 0o777, PRIVATE_FILE_MODE)
        loaded = load_token_store(self.path)
        self.assertEqual(loaded["tokens"][0]["hash"], record["hash"])
        self.assertTrue(verify_token(raw, loaded["tokens"]))
        self.assertNotIn(raw, self.path.read_text(encoding="utf-8"))

    def test_missing_store_is_empty(self):
        self.assertEqual(load_token_store(self.path)["tokens"], [])

    def test_malformed_store_is_rejected(self):
        self.path.write_text('{"tokens": [{"label": "no hash"}]}', encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_token_store(self.path)


if __name__ == "__main__":
    unittest.main()
