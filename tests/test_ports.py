"""Port probing and allocation."""

from __future__ import annotations

import socket
import unittest

from tests import support  # noqa: F401

from gardaneh.errors import PortUnavailable
from gardaneh.ports import find_available_port, is_port_available


class PortTests(unittest.TestCase):
    def test_free_port_reports_available(self):
        port = support.free_port()
        self.assertTrue(is_port_available("127.0.0.1", port))

    def test_bound_port_reports_unavailable(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen(1)
            port = sock.getsockname()[1]
            self.assertFalse(is_port_available("127.0.0.1", port))

    def test_invalid_ports_are_unavailable(self):
        for port in (0, -1, 70000):
            with self.subTest(port=port):
                self.assertFalse(is_port_available("127.0.0.1", port))

    def test_allocation_skips_reserved_ports(self):
        base = support.free_port()
        chosen = find_available_port("127.0.0.1", (base, base + 20), [base, base + 1])
        self.assertNotIn(chosen, (base, base + 1))
        self.assertLess(base, chosen)

    def test_empty_range_is_refused(self):
        with self.assertRaises(PortUnavailable):
            find_available_port("127.0.0.1", (8900, 8900))


if __name__ == "__main__":
    unittest.main()
