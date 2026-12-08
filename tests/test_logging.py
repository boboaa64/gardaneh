"""Log redaction and private log files."""

from __future__ import annotations

import logging
import unittest

from tests import support  # noqa: F401

from gardaneh.logging_setup import RedactingFilter, close_logging, configure_logging


class RedactionTests(unittest.TestCase):
    def setUp(self):
        self.records = []

        class Capture(logging.Handler):
            def emit(inner, record):  # noqa: N805
                self.records.append(record.getMessage())

        self.logger = configure_logging("DEBUG", None, stderr=False)
        self.logger.addHandler(Capture())

    def tearDown(self):
        close_logging(self.logger)

    def test_bearer_header_is_redacted(self):
        self.logger.info("incoming Authorization: Bearer gardaneh_supersecret")
        self.assertNotIn("gardaneh_supersecret", self.records[-1])
        self.assertIn("****", self.records[-1])

    def test_key_value_pairs_are_redacted(self):
        self.logger.info('config api_key="abcd1234" token=efgh5678 password: hunter2')
        message = self.records[-1]
        for secret in ("abcd1234", "efgh5678", "hunter2"):
            self.assertNotIn(secret, message)

    def test_ordinary_messages_survive(self):
        self.logger.info("served instance=demo model=mock-small")
        self.assertEqual(self.records[-1], "served instance=demo model=mock-small")

    def test_filter_is_reusable(self):
        record = logging.LogRecord("x", logging.INFO, __file__, 1,
                                   "Bearer abcdef", None, None)
        self.assertTrue(RedactingFilter().filter(record))
        self.assertNotIn("abcdef", record.getMessage())


class LogFileTests(unittest.TestCase):
    def test_log_file_is_created_private(self):
        root = support.temp_root()
        self.addCleanup(support.cleanup, root)
        logger = configure_logging("INFO", root / "state" / "gateway.log", stderr=False)
        logger.info("hello")
        for handler in logger.handlers:
            handler.flush()
        path = root / "state" / "gateway.log"
        self.assertTrue(path.exists())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual((root / "state").stat().st_mode & 0o777, 0o700)
        close_logging(logger)


if __name__ == "__main__":
    unittest.main()
