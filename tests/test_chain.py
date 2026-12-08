"""Chain behaviour: failover, cooldown, recovery, persistence and validation."""

from __future__ import annotations

import unittest

from tests import support  # noqa: F401

from gardaneh.errors import ConfigError, ProviderError
from gardaneh.providers.base import ChatMessage
from gardaneh.providers.chain import ChainProvider
from gardaneh.providers.registry import create_provider

MESSAGES = [ChatMessage(role="user", content="ping")]


def chain_options(services, **overrides):
    options = {"services": services, "cooldown_seconds": 30, "max_attempts": 4}
    options.update(overrides)
    return options


def flaky_then_standby():
    return chain_options([
        {"name": "flaky", "type": "mock",
         "options": {"models": ["m1"], "fail_times": 1}},
        {"name": "standby", "type": "mock",
         "options": {"models": ["m1"], "prefix": "[standby]"}},
    ])


class FailoverTests(unittest.TestCase):
    def setUp(self):
        self.root = support.temp_root()
        self.addCleanup(support.cleanup, self.root)
        self.context = {"state_dir": str(self.root)}

    def build(self, options):
        return create_provider("chain", options, {}, self.context)

    def test_first_request_fails_over_to_the_next_member(self):
        provider = self.build(flaky_then_standby())
        result = provider.chat("m1", MESSAGES)
        self.assertEqual(result.via, "standby")
        self.assertTrue(result.text.startswith("[standby]"))
        states = {state.name: state for state in provider.services()}
        self.assertEqual(states["flaky"].failures, 1)
        self.assertFalse(states["flaky"].is_healthy())
        self.assertTrue(states["standby"].is_healthy())

    def test_model_list_is_the_union_of_members(self):
        provider = self.build(chain_options([
            {"name": "a", "type": "mock", "options": {"models": ["shared", "only-a"]}},
            {"name": "b", "type": "mock", "options": {"models": ["shared", "only-b"]}},
        ]))
        self.assertEqual(provider.list_models(), ["shared", "only-a", "only-b"])

    def test_active_service_skips_a_parked_member(self):
        provider = self.build(flaky_then_standby())
        self.assertEqual(provider.active_service(), "flaky")
        provider.chat("m1", MESSAGES)
        self.assertEqual(provider.active_service(), "standby")

    def test_recovery_through_the_health_probe(self):
        provider = self.build(flaky_then_standby())
        provider.chat("m1", MESSAGES)
        self.assertFalse(provider.services()[0].is_healthy())
        probed = provider.probe_all()
        self.assertEqual(len(probed), 1)
        self.assertTrue(provider.services()[0].is_healthy())
        self.assertEqual(provider.chat("m1", MESSAGES).via, "flaky")

    def test_all_members_failing_reports_every_attempt(self):
        provider = self.build(chain_options([
            {"name": "down-a", "type": "mock", "options": {"always_fail": True}},
            {"name": "down-b", "type": "mock", "options": {"always_fail": True}},
        ]))
        with self.assertRaises(ProviderError) as caught:
            provider.chat("mock-small", MESSAGES)
        attempts = caught.exception.detail["attempts"]
        self.assertEqual([item["service"] for item in attempts], ["down-a", "down-b"])
        for item in attempts:
            self.assertNotIn("api_key", item)

    def test_max_attempts_bounds_the_tries(self):
        provider = self.build(chain_options([
            {"name": "d1", "type": "mock", "options": {"always_fail": True}},
            {"name": "d2", "type": "mock", "options": {"always_fail": True}},
            {"name": "d3", "type": "mock", "options": {"always_fail": True}},
        ], max_attempts=2))
        with self.assertRaises(ProviderError) as caught:
            provider.chat("mock-small", MESSAGES)
        self.assertEqual(len(caught.exception.detail["attempts"]), 2)

    def test_round_robin_rotates_the_starting_member(self):
        provider = self.build(chain_options([
            {"name": "first", "type": "mock", "options": {"models": ["m1"]}},
            {"name": "second", "type": "mock", "options": {"models": ["m1"]}},
        ], strategy="round_robin"))
        self.assertEqual(provider.chat("m1", MESSAGES).via, "first")
        self.assertEqual(provider.chat("m1", MESSAGES).via, "second")

    def test_health_state_survives_a_restart_through_the_state_file(self):
        provider = self.build(flaky_then_standby())
        provider.chat("m1", MESSAGES)
        provider.close()

        self.assertTrue((self.root / "chain-health.json").exists())
        self.assertEqual((self.root / "chain-health.json").stat().st_mode & 0o777, 0o600)

        restarted = self.build(flaky_then_standby())
        states = {state.name: state for state in restarted.services()}
        self.assertEqual(states["flaky"].failures, 1)
        self.assertFalse(states["flaky"].is_healthy())
        self.assertEqual(restarted.chat("m1", MESSAGES).via, "standby")

    def test_one_instance_state_does_not_leak_into_another(self):
        other_root = support.temp_root()
        self.addCleanup(support.cleanup, other_root)
        provider = self.build(flaky_then_standby())
        provider.chat("m1", MESSAGES)
        provider.close()

        isolated = create_provider("chain", flaky_then_standby(), {},
                                   {"state_dir": str(other_root)})
        states = {state.name: state for state in isolated.services()}
        self.assertEqual(states["flaky"].failures, 0)
        self.assertTrue(states["flaky"].is_healthy())

    def test_status_snapshot_shape(self):
        provider = self.build(flaky_then_standby())
        status = provider.status()
        self.assertEqual(status["provider"], "chain")
        self.assertEqual(status["active_service"], "flaky")
        self.assertEqual([item["name"] for item in status["services"]], ["flaky", "standby"])
        self.assertIn("updated_at", status)

    def test_health_loop_starts_and_stops(self):
        provider = self.build(chain_options([
            {"name": "only", "type": "mock", "options": {"models": ["m1"]}},
        ], health_interval_seconds=1))
        self.assertTrue(provider.start_health_loop())
        self.assertTrue(provider.start_health_loop())  # idempotent
        provider.stop_health_loop()
        self.assertTrue(provider.start_health_loop())

        disabled = self.build(chain_options([
            {"name": "only", "type": "mock", "options": {"models": ["m1"]}},
        ], health_probe_enabled=False))
        self.assertFalse(disabled.start_health_loop())


class ChainValidationTests(unittest.TestCase):
    def build(self, options):
        return create_provider("chain", options, {}, {})

    def test_services_are_required(self):
        for options in ({}, {"services": []}, {"services": "nope"}):
            with self.subTest(options=options), self.assertRaises(ConfigError):
                self.build(options)

    def test_nested_chains_are_refused(self):
        with self.assertRaises(ConfigError):
            self.build(chain_options([{"name": "inner", "type": "chain",
                                       "options": {"services": []}}]))

    def test_duplicate_names_are_refused(self):
        with self.assertRaises(ConfigError):
            self.build(chain_options([
                {"name": "same", "type": "mock", "options": {}},
                {"name": "same", "type": "mock", "options": {}},
            ]))

    def test_member_needs_a_type_and_object_options(self):
        with self.assertRaises(ConfigError):
            self.build(chain_options([{"name": "x"}]))
        with self.assertRaises(ConfigError):
            self.build(chain_options([{"name": "x", "type": "mock", "options": 5}]))

    def test_option_ranges_are_checked(self):
        services = [{"name": "a", "type": "mock", "options": {}}]
        for overrides in ({"cooldown_seconds": -1}, {"max_attempts": 0},
                          {"strategy": "random"}, {"health_interval_seconds": 0.1}):
            with self.subTest(overrides=overrides), self.assertRaises(ConfigError):
                self.build(chain_options(services, **overrides))

    def test_session_key_selects_a_per_member_credential_block(self):
        options = chain_options([{
            "name": "a", "type": "openai_compatible",
            "options": {"session_key": "svc-a", "base_url": "http://127.0.0.1:1/v1",
                        "models": ["m1"]},
        }])
        session = {"svc-a": {"api_key": "sekret"}, "other": {"api_key": "ignored"}}
        provider = ChainProvider(options, session)
        # the member's own credential block is what the adapter received
        self.assertEqual(provider._members[0].session["api_key"], "sekret")

    def test_session_key_must_be_a_string(self):
        with self.assertRaises(ConfigError):
            ChainProvider(chain_options([{
                "name": "a", "type": "mock", "options": {"session_key": 5},
            }]), {})


if __name__ == "__main__":
    unittest.main()
