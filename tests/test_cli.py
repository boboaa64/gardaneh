"""Command-line behaviour."""

from __future__ import annotations

import contextlib
import io
import json
import unittest

from tests import support  # noqa: F401

from gardaneh.cli import main


class CliTests(unittest.TestCase):
    def setUp(self):
        self.root = support.temp_root()
        self.addCleanup(support.cleanup, self.root)

    @staticmethod
    def field(output, key):
        """Read ``key : value`` out of a CLI summary block."""
        for line in output.splitlines():
            name, _, value = line.partition(":")
            if name.strip() == key:
                return value.strip()
        raise AssertionError("no {!r} line in {!r}".format(key, output))

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["--data-root", str(self.root)] + list(argv))
        return code, out.getvalue()

    def init(self, name="demo", *extra):
        code, out = self.run_cli("init", name, *extra)
        self.assertEqual(code, 0, out)
        return out

    def test_init_prints_one_token_and_creates_the_instance(self):
        out = self.init()
        self.assertIn("access token", out)
        self.assertTrue((self.root / "instances" / "demo" / "config.json").exists())
        self.assertEqual(out.count("gardaneh_"), 1)

    def test_init_with_chain_options_from_a_file(self):
        options = support.PROJECT_ROOT / "examples" / "chain-options.deepseek.json"
        out = self.init("chained", "--provider", "chain", "--options-file", str(options))
        self.assertIn("chain", out)
        code, shown = self.run_cli("show", "chained")
        self.assertEqual(code, 0)
        config = json.loads(shown)
        names = [service["name"] for service in config["provider"]["options"]["services"]]
        self.assertEqual(names, ["deepseek", "local-runtime", "mock-guard"])

    def test_invalid_name_fails(self):
        code, _ = self.run_cli("init", "../escape")
        self.assertEqual(code, 1)

    def test_missing_instance_fails(self):
        code, _ = self.run_cli("show", "ghost")
        self.assertEqual(code, 1)

    def test_list_json(self):
        self.init("alpha")
        self.init("beta")
        code, out = self.run_cli("list", "--json")
        self.assertEqual(code, 0)
        names = [item["name"] for item in json.loads(out)]
        self.assertEqual(names, ["alpha", "beta"])

    def test_token_lifecycle(self):
        self.init()
        code, out = self.run_cli("token", "add", "demo", "--label", "extra")
        self.assertEqual(code, 0)
        token = self.field(out, "token")
        token_id = self.field(out, "token id")

        code, out = self.run_cli("token", "list", "demo")
        self.assertEqual(code, 0)
        self.assertEqual(out.count("active"), 2)

        code, _ = self.run_cli("token", "revoke", "demo", "--id", token_id)
        self.assertEqual(code, 0)
        code, out = self.run_cli("token", "list", "demo")
        self.assertIn("revoked", out)
        self.assertNotIn(token, out)

    def test_revoking_an_unknown_token_fails(self):
        self.init()
        code, _ = self.run_cli("token", "revoke", "demo", "--id", "does-not-exist")
        self.assertEqual(code, 1)

    def test_status_and_services(self):
        self.init()
        code, out = self.run_cli("status", "demo")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["active_service"], "mock")

        code, out = self.run_cli("services", "demo")
        self.assertEqual(code, 0)
        self.assertIn("single service", out)

    def test_services_for_a_chain_lists_every_member(self):
        options = support.PROJECT_ROOT / "examples" / "chain-options.deepseek.json"
        self.init("chained", "--provider", "chain", "--options-file", str(options))
        code, out = self.run_cli("services", "chained")
        self.assertEqual(code, 0)
        for name in ("deepseek", "local-runtime", "mock-guard"):
            self.assertIn(name, out)
        self.assertIn("active service", out)

    def test_doctor_passes_on_a_fresh_instance(self):
        self.init()
        code, out = self.run_cli("doctor")
        self.assertEqual(code, 1 if "problems found" in out else 0)
        self.assertNotIn("problems found", out)

    def test_doctor_detects_a_broken_instance(self):
        self.init()
        (self.root / "instances" / "demo" / "config.json").write_text("{oops", encoding="utf-8")
        code, out = self.run_cli("doctor")
        self.assertEqual(code, 1)
        self.assertIn("problems found", out)

    def test_providers_command(self):
        code, out = self.run_cli("providers")
        self.assertEqual(code, 0)
        self.assertEqual(out.split(), ["chain", "http_template", "mock", "openai_compatible"])

    def test_no_subcommand_prints_help(self):
        code, _ = self.run_cli()
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
