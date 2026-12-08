"""Configuration schema and validation."""

from __future__ import annotations

import json
import unittest

from tests import support  # noqa: F401  (sys.path bootstrap)

from gardaneh.config import (
    DEFAULT_HOST,
    SCHEMA_VERSION,
    Config,
    load_config,
    parse_config,
    save_config,
)
from gardaneh.errors import ConfigError


def minimal(**overrides):
    payload = {
        "version": 1,
        "instance": "alpha",
        "server": {"host": DEFAULT_HOST, "port": 8800},
        "auth": {"enabled": True, "tokens_file": "tokens.json"},
        "provider": {"type": "mock", "options": {}},
        "logging": {"level": "INFO", "file": "state/gateway.log"},
    }
    payload.update(overrides)
    return payload


class ParseConfigTests(unittest.TestCase):
    def test_minimal_config_is_accepted(self):
        config = parse_config(minimal())
        self.assertIsInstance(config, Config)
        self.assertEqual(config.instance, "alpha")
        self.assertEqual(config.version, SCHEMA_VERSION)
        self.assertEqual(config.address, "127.0.0.1:8800")

    def test_unknown_top_level_key_is_rejected(self):
        with self.assertRaises(ConfigError):
            parse_config(minimal(extra=True))

    def test_unknown_nested_key_is_rejected(self):
        with self.assertRaises(ConfigError):
            parse_config(minimal(server={"host": DEFAULT_HOST, "port": 8800, "typo": 1}))

    def test_port_out_of_range_is_rejected(self):
        for port in (80, 70000):
            with self.subTest(port=port), self.assertRaises(ConfigError):
                parse_config(minimal(server={"host": DEFAULT_HOST, "port": port}))

    def test_remote_host_needs_explicit_acknowledgement(self):
        with self.assertRaises(ConfigError):
            parse_config(minimal(server={"host": "0.0.0.0", "port": 8800}))
        config = parse_config(
            minimal(server={"host": "0.0.0.0", "port": 8800, "allow_remote": True})
        )
        self.assertTrue(config.server.allow_remote)

    def test_tokens_file_may_not_escape_the_instance(self):
        for name in ("../tokens.json", "sub/tokens.json", "", "."):
            with self.subTest(name=name), self.assertRaises(ConfigError):
                parse_config(minimal(auth={"enabled": True, "tokens_file": name}))

    def test_log_file_may_not_escape_the_instance(self):
        with self.assertRaises(ConfigError):
            parse_config(minimal(logging={"level": "INFO", "file": "../../etc/passwd"}))

    def test_log_level_is_checked(self):
        with self.assertRaises(ConfigError):
            parse_config(minimal(logging={"level": "CHATTY", "file": "state/gateway.log"}))

    def test_boolean_fields_reject_strings(self):
        with self.assertRaises(ConfigError):
            parse_config(minimal(auth={"enabled": "yes"}))

    def test_error_reports_every_problem(self):
        with self.assertRaises(ConfigError) as caught:
            parse_config(minimal(server={"host": "0.0.0.0", "port": 1}, extra=1))
        problems = caught.exception.to_payload()["error"]["detail"]["problems"]
        self.assertGreaterEqual(len(problems), 3)

    def test_round_trip_through_disk(self):
        root = support.temp_root()
        self.addCleanup(support.cleanup, root)
        path = root / "config.json"
        config = parse_config(minimal())
        save_config(path, config)
        self.assertEqual(load_config(path).to_dict(), config.to_dict())

    def test_missing_file_is_a_config_error(self):
        root = support.temp_root()
        self.addCleanup(support.cleanup, root)
        with self.assertRaises(ConfigError):
            load_config(root / "nope.json")

    def test_non_object_file_is_rejected(self):
        root = support.temp_root()
        self.addCleanup(support.cleanup, root)
        path = root / "config.json"
        path.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_config(path)


if __name__ == "__main__":
    unittest.main()
