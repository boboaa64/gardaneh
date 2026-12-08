"""Instance creation, isolation and name handling."""

from __future__ import annotations

import socket
import unittest

from tests import support  # noqa: F401

from gardaneh.errors import InstanceExists, InstanceNotFound, InvalidInstanceName, PortUnavailable
from gardaneh.instances import (
    create_instance,
    list_instances,
    load_tokens,
    read_session,
    resolve_instance,
    used_ports,
    validate_instance_name,
)
from gardaneh.paths import PRIVATE_FILE_MODE


class InstanceNameTests(unittest.TestCase):
    def test_valid_names(self):
        for name in ("a", "demo", "deepseek-first", "a" * 32, "svc.1_2"):
            with self.subTest(name=name):
                self.assertEqual(validate_instance_name(name), name)

    def test_invalid_names(self):
        bad = ("", "-lead", "_lead", "Upper", "has space", "../escape", "a/b", "a" * 33, "..")
        for name in bad:
            with self.subTest(name=name), self.assertRaises(InvalidInstanceName):
                validate_instance_name(name)


class InstanceLayoutTests(unittest.TestCase):
    def setUp(self):
        self.root = support.temp_root()
        self.addCleanup(support.cleanup, self.root)

    def test_two_instances_are_fully_separated(self):
        first, token_a = create_instance(self.root, "alpha")
        second, token_b = create_instance(self.root, "beta")

        self.assertNotEqual(first.directory, second.directory)
        self.assertNotEqual(first.config_file, second.config_file)
        self.assertNotEqual(first.session_file, second.session_file)
        self.assertNotEqual(first.tokens_file, second.tokens_file)
        self.assertNotEqual(first.config.server.port, second.config.server.port)
        self.assertNotEqual(token_a, token_b)

        for path in (first.session_file, first.tokens_file,
                     second.session_file, second.tokens_file):
            self.assertEqual(path.stat().st_mode & 0o777, PRIVATE_FILE_MODE, path.name)
        self.assertEqual(first.state_dir.stat().st_mode & 0o777, 0o700)

        # credentials never leak between instances
        self.assertEqual(len(load_tokens(first)["tokens"]), 1)
        self.assertEqual(load_tokens(first)["tokens"][0]["hash"],
                         load_tokens(first)["tokens"][0]["hash"])
        self.assertNotEqual(load_tokens(first)["tokens"][0]["hash"],
                            load_tokens(second)["tokens"][0]["hash"])
        self.assertEqual(read_session(first), {})

    def test_creating_twice_is_refused(self):
        create_instance(self.root, "alpha")
        with self.assertRaises(InstanceExists):
            create_instance(self.root, "alpha")

    def test_force_replaces_an_existing_instance(self):
        create_instance(self.root, "alpha")
        instance, _ = create_instance(self.root, "alpha", overwrite=True)
        self.assertTrue(instance.config_file.exists())

    def test_fixed_port_collision_between_instances_is_refused(self):
        create_instance(self.root, "alpha", port=8811)
        with self.assertRaises(PortUnavailable):
            create_instance(self.root, "beta", port=8811)

    def test_resolve_reports_missing_instance(self):
        with self.assertRaises(InstanceNotFound):
            resolve_instance(self.root, "ghost")

    def test_listing_and_used_ports(self):
        alpha, _ = create_instance(self.root, "alpha")
        beta, _ = create_instance(self.root, "beta")
        names = [listing.name for listing in list_instances(self.root)]
        self.assertEqual(names, ["alpha", "beta"])
        self.assertEqual(sorted(used_ports(self.root)),
                         sorted([alpha.config.server.port, beta.config.server.port]))
        self.assertEqual(used_ports(self.root, exclude="alpha"), [beta.config.server.port])

    def test_broken_instance_is_listed_as_invalid(self):
        instance, _ = create_instance(self.root, "alpha")
        instance.config_file.write_text("{not json", encoding="utf-8")
        listing = list_instances(self.root)[0]
        self.assertFalse(listing.valid)
        self.assertIsNotNone(listing.error)

    def test_partial_creation_leaves_nothing_behind(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen(1)
            port = int(busy.getsockname()[1])
            with self.assertRaises(PortUnavailable):
                create_instance(self.root, "alpha", port=port)
        self.assertEqual(list_instances(self.root), [])


if __name__ == "__main__":
    unittest.main()
