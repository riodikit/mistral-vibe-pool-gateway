#!/usr/bin/env python3
"""Tests for poolctl: key discovery, env precedence, and safe config edits.

Everything here is filesystem- and network-free against real services:
temp directories stand in for $HOME, and the gateway calls are faked.
Run: python3 -m unittest discover -s tests -v   (from ~/mistral-gateway)
"""
import importlib
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import poolctl  # noqa: E402


class PoolctlTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.patches = [
            mock.patch.object(poolctl, "HOME", self.tmp),
            mock.patch.object(poolctl, "GATEWAY_DIR", self.tmp / "mistral-gateway"),
            mock.patch.object(poolctl, "GATEWAY_ENV", self.tmp / "mistral-gateway" / "gateway.env"),
            mock.patch.object(poolctl, "UNIT_DIR", self.tmp / ".config" / "systemd" / "user"),
            mock.patch.object(poolctl, "UNIT_FILE",
                              self.tmp / ".config" / "systemd" / "user" / "mistral-gateway.service"),
            mock.patch.object(poolctl, "SYSTEM_UNIT_FILE",
                              self.tmp / "etc" / "systemd" / "system" / "mistral-gateway.service"),
            mock.patch.object(poolctl, "HERMES_ENV", self.tmp / ".hermes" / ".env"),
            mock.patch.object(poolctl, "OPENCODE_JSON",
                              self.tmp / ".config" / "opencode" / "opencode.json"),
            mock.patch.object(poolctl, "OPENCODE_DB",
                              self.tmp / ".local" / "share" / "opencode" / "opencode.db"),
        ]
        for patch in self.patches:
            patch.start()
        (self.tmp / "mistral-gateway").mkdir(parents=True)

    def tearDown(self) -> None:
        for patch in reversed(self.patches):
            patch.stop()


class TestEnvHelpers(PoolctlTestCase):
    def test_parse_handles_comments_quotes_and_blanks(self):
        values = poolctl._parse_env_text(
            "# comment\n\nVIBE_KEY='abc'\nPORT=8788\nexport BAD=1\n"
        )
        self.assertEqual(values["VIBE_KEY"], "abc")
        self.assertEqual(values["PORT"], "8788")

    def test_write_replaces_in_place_and_drops_duplicates(self):
        env = self.tmp / "e.env"
        env.write_text("A=1\nB=2\nA=3\n")
        poolctl._write_env_value(env, "A", "9")
        self.assertEqual(env.read_text().splitlines(), ["A=9", "B=2"])
        self.assertEqual(env.stat().st_mode & 0o777, 0o600)

    def test_write_appends_when_missing(self):
        env = self.tmp / "e.env"
        env.write_text("A=1\n")
        poolctl._write_env_value(env, "GATEWAY_KEY", "k")
        self.assertIn("GATEWAY_KEY=k", env.read_text().splitlines())

    def test_gateway_env_file_wins_over_shell(self):
        """gateway.py does os.environ.update(gateway.env); status must report the same."""
        env = self.tmp / "g.env"
        env.write_text("PORT=8788\nVIBE_KEY=from-file\n")
        with mock.patch.object(poolctl, "GATEWAY_ENV", env), \
             mock.patch.dict(os.environ, {"VIBE_KEY": "from-shell"}):
            self.assertEqual(poolctl._gateway_env()["VIBE_KEY"], "from-file")

    def test_base_url_names_loopback_when_bound_to_all(self):
        self.assertEqual(poolctl._base_url({"BIND": "0.0.0.0", "PORT": "9100"}),
                         "http://127.0.0.1:9100/v1")

    def test_mask_never_returns_the_whole_secret(self):
        secret = "mstrl_abcdefghijklmnopqrstuvwxyz"
        masked = poolctl._mask(secret)
        self.assertNotIn(secret, masked)
        self.assertTrue(masked.startswith("mstrl_"))


class TestKeyDiscovery(PoolctlTestCase):
    def test_looks_like_key(self):
        self.assertTrue(poolctl._looks_like_key("mstrl_" + "x" * 39))
        self.assertFalse(poolctl._looks_like_key(""))
        self.assertFalse(poolctl._looks_like_key("short"))
        self.assertFalse(poolctl._looks_like_key("two\nlines" + "x" * 40))

    def test_vibe_env_used_when_keyring_empty(self):
        vibe_env = self.tmp / ".vibe" / ".env"
        vibe_env.parent.mkdir(parents=True)
        vibe_env.write_text("MISTRAL_API_KEY=mstrl_" + "a" * 39 + "\n")
        with mock.patch.object(poolctl, "_key_from_keyring", return_value=None):
            self.assertEqual(poolctl.resolve_vibe_key(), "mstrl_" + "a" * 39)

    def test_shell_key_beats_everything(self):
        with mock.patch.object(poolctl, "_key_from_keyring", return_value="mstrl_keyring"), \
             mock.patch.dict(os.environ, {"VIBE_KEY": "mstrl_shell"}):
            self.assertEqual(poolctl.resolve_vibe_key(), "mstrl_shell")

    def test_no_key_anywhere_is_none(self):
        with mock.patch.object(poolctl, "_key_from_keyring", return_value=None), \
             mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(poolctl.resolve_vibe_key())


class TestHermesPatch(PoolctlTestCase):
    CONFIG = (
        "model:\n"
        "  default: deepseek-v4-1-flash-1017\n"
        "  provider: mvibe\n"
        "  base_url: 'https://dead.trycloudflare.com/v1'\n"
        "  key_env: HERMES_CUSTOM_MVIBE_API_KEY\n"
        "providers:\n"
        "  mvibe:\n"
        "    name: mvibe\n"
        "    base_url: https://dead.trycloudflare.com/v1\n"
        "    model: deepseek-v4-1-flash-1017\n"
        "  bkj:\n"
        "    base_url: https://ai.example/v1\n"
    )

    def _config(self) -> pathlib.Path:
        path = self.tmp / ".hermes" / "config.yaml"
        path.parent.mkdir(parents=True)
        path.write_text(self.CONFIG)
        return path

    def test_patches_both_spots_and_leaves_other_providers(self):
        path = self._config()
        outcome = poolctl._patch_yaml_base_url(path, "http://127.0.0.1:8788/v1")
        text = path.read_text()
        self.assertIn("updated", outcome)
        self.assertNotIn("trycloudflare", text)
        self.assertEqual(text.count("http://127.0.0.1:8788/v1"), 2)
        self.assertIn("https://ai.example/v1", text)  # bkj untouched

    def test_idempotent_and_leaves_no_backup(self):
        path = self._config()
        poolctl._patch_yaml_base_url(path, "http://127.0.0.1:8788/v1")
        backups = list(path.parent.glob("config.yaml.bak-pool-*"))
        for backup in backups:
            backup.unlink()
        outcome = poolctl._patch_yaml_base_url(path, "http://127.0.0.1:8788/v1")
        self.assertIn("already", outcome)
        self.assertEqual(list(path.parent.glob("config.yaml.bak-pool-*")), [])

    def test_keeps_quotes_style(self):
        path = self._config()
        poolctl._patch_yaml_base_url(path, "http://127.0.0.1:8788/v1")
        self.assertIn("base_url: 'http://127.0.0.1:8788/v1'", path.read_text())

    def test_missing_base_url_is_reported_not_crashed(self):
        path = self.tmp / ".hermes" / "config.yaml"
        path.parent.mkdir(parents=True)
        path.write_text("other: value\n")
        self.assertIn("untouched", poolctl._patch_yaml_base_url(path, "http://x/v1"))


class TestOpenCodePatch(PoolctlTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = self.tmp / ".config" / "opencode" / "opencode.json"
        self.config.parent.mkdir(parents=True)
        self.config.write_text(json.dumps({
            "model": "keep/me",
            "providers": {"existing": {"name": "existing"}},
            "disabled_providers": [poolctl.PROVIDER_ID, "keep"],
        }))
        import sqlite3
        self.db = self.tmp / ".local" / "share" / "opencode" / "opencode.db"
        self.db.parent.mkdir(parents=True)
        connection = sqlite3.connect(self.db)
        connection.execute(
            "CREATE TABLE credential (id text PRIMARY KEY, integration_id text,"
            " label text NOT NULL, value text NOT NULL, connector_id text,"
            " method_id text, active integer, time_created integer NOT NULL,"
            " time_updated integer NOT NULL)")
        connection.commit()
        connection.close()

    def _install_gateway(self):
        poolctl._write_env_value(poolctl.GATEWAY_ENV, "GATEWAY_KEY", "gwkey")
        poolctl._write_env_value(poolctl.GATEWAY_ENV, "PORT", "8788")
        poolctl._write_env_value(poolctl.GATEWAY_ENV, "BIND", "127.0.0.1")

    def test_adds_provider_and_credential_without_touching_rest(self):
        self._install_gateway()
        with mock.patch.object(poolctl, "_get_json",
                               return_value=(200, {"data": [{"id": "m1"}, {"id": "m2"}]})):
            self.assertEqual(poolctl.connect_opencode("opencode"), 0)
        config = json.loads(self.config.read_text())
        self.assertEqual(config["model"], "keep/me")
        self.assertIn("existing", config["providers"])
        self.assertEqual(config["providers"][poolctl.PROVIDER_ID]["settings"]["baseURL"],
                         "http://127.0.0.1:8788/v1")
        self.assertEqual(len(config["providers"][poolctl.PROVIDER_ID]["models"]), 2)
        self.assertNotIn(poolctl.PROVIDER_ID, config["disabled_providers"])
        self.assertIn("keep", config["disabled_providers"])

        import sqlite3
        rows = list(sqlite3.connect(self.db).execute(
            "SELECT integration_id, value FROM credential"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], poolctl.PROVIDER_ID)
        self.assertEqual(json.loads(rows[0][1])["key"], "gwkey")

    def test_credential_upsert_is_idempotent(self):
        poolctl._store_opencode_credential(poolctl.PROVIDER_ID, "old")
        poolctl._store_opencode_credential(poolctl.PROVIDER_ID, "new")
        import sqlite3
        rows = list(sqlite3.connect(self.db).execute("SELECT value FROM credential"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(json.loads(rows[0][0])["key"], "new")

    def test_model_limits_follow_upstream_metadata(self):
        self._install_gateway()
        payload = {"data": [
            {"id": "mistral-5-flash", "max_context_length": 1048576},
            {"id": "mistral-medium-latest", "max_context_length": 262144},
            {"id": "no-metadata-at-all"},
        ]}
        with mock.patch.object(poolctl, "_get_json", return_value=(200, payload)):
            self.assertEqual(poolctl.connect_opencode("opencode"), 0)
        models = json.loads(self.config.read_text())["providers"][poolctl.PROVIDER_ID]["models"]
        self.assertEqual(models["mistral-5-flash"]["limit"]["context"], 1048576)
        self.assertEqual(models["mistral-medium-latest"]["limit"]["context"], 262144)
        self.assertEqual(models["no-metadata-at-all"]["limit"]["context"], 262144)

    def test_no_gateway_key_fails_before_writing(self):
        before = self.config.read_text()
        self.assertEqual(poolctl.connect_opencode("opencode"), 1)
        self.assertEqual(self.config.read_text(), before)

    def test_missing_config_is_an_error(self):
        self._install_gateway()
        self.config.unlink()
        self.assertEqual(poolctl.connect_opencode("opencode"), 1)


class TestSetup(PoolctlTestCase):
    def test_setup_installs_then_connects_every_client(self):
        with mock.patch.object(poolctl, "cmd_install", return_value=0) as install, \
             mock.patch.object(poolctl, "cmd_connect", return_value=0) as connect:
            rc = poolctl.cmd_setup(mock.Mock(no_clients=False))
        self.assertEqual(rc, 0)
        install.assert_called_once()
        self.assertEqual(connect.call_args.args[0].client, "all")

    def test_setup_stops_when_install_fails(self):
        with mock.patch.object(poolctl, "cmd_install", return_value=2), \
             mock.patch.object(poolctl, "cmd_connect") as connect:
            self.assertEqual(poolctl.cmd_setup(mock.Mock(no_clients=False)), 2)
        connect.assert_not_called()

    def test_setup_no_clients_skips_connectors(self):
        with mock.patch.object(poolctl, "cmd_install", return_value=0), \
             mock.patch.object(poolctl, "cmd_connect") as connect:
            self.assertEqual(poolctl.cmd_setup(mock.Mock(no_clients=True)), 0)
        connect.assert_not_called()


class TestUninstall(PoolctlTestCase):
    def _unit(self) -> pathlib.Path:
        poolctl.UNIT_FILE.parent.mkdir(parents=True, exist_ok=True)
        poolctl.UNIT_FILE.write_text("[Unit]\nDescription=test\n")
        return poolctl.UNIT_FILE

    def test_stops_and_removes_the_unit_but_keeps_key_and_data(self):
        unit = self._unit()
        poolctl._write_env_value(poolctl.GATEWAY_ENV, "VIBE_KEY", "mstrl_" + "x" * 39)
        (poolctl.GATEWAY_DIR / "usage.db").write_text("")
        with mock.patch.object(poolctl, "_systemctl") as systemctl:
            self.assertEqual(poolctl.cmd_uninstall(mock.Mock(purge=False, system=False)), 0)
        self.assertFalse(unit.exists())
        self.assertTrue(poolctl.GATEWAY_ENV.exists())
        self.assertTrue((poolctl.GATEWAY_DIR / "usage.db").exists())
        calls = [call.args for call in systemctl.call_args_list]
        self.assertIn(("disable", "--now", poolctl.SERVICE), calls)
        self.assertIn(("daemon-reload",), calls)

    def test_purge_removes_key_and_databases(self):
        self._unit()
        poolctl._write_env_value(poolctl.GATEWAY_ENV, "VIBE_KEY", "mstrl_" + "x" * 39)
        (poolctl.GATEWAY_DIR / "usage.db").write_text("")
        (poolctl.GATEWAY_DIR / "pool_state.json").write_text("{}")
        with mock.patch.object(poolctl, "_systemctl"):
            self.assertEqual(poolctl.cmd_uninstall(mock.Mock(purge=True, system=False)), 0)
        self.assertFalse(poolctl.GATEWAY_ENV.exists())
        self.assertFalse((poolctl.GATEWAY_DIR / "usage.db").exists())
        self.assertFalse((poolctl.GATEWAY_DIR / "pool_state.json").exists())

    def test_missing_unit_is_not_an_error(self):
        with mock.patch.object(poolctl, "_systemctl"):
            self.assertEqual(poolctl.cmd_uninstall(mock.Mock(purge=False, system=False)), 0)


class TestServiceUnit(PoolctlTestCase):
    def test_unit_points_at_this_checkout(self):
        poolctl._write_unit(False)
        text = poolctl.UNIT_FILE.read_text()
        self.assertIn(f"WorkingDirectory={poolctl.GATEWAY_DIR}", text)
        self.assertIn(str(poolctl.GATEWAY_DIR / "gateway.py"), text)
        self.assertIn("WantedBy=default.target", text)

    def test_unit_rewritten_when_it_points_elsewhere(self):
        poolctl.UNIT_FILE.parent.mkdir(parents=True)
        poolctl.UNIT_FILE.write_text("[Service]\nWorkingDirectory=/root/mistral-gateway\n")
        poolctl._write_unit(False)
        self.assertNotIn("/root/mistral-gateway", poolctl.UNIT_FILE.read_text())

    def test_unit_is_idempotent(self):
        poolctl._write_unit(False)
        first = poolctl.UNIT_FILE.stat().st_mtime_ns
        poolctl._write_unit(False)
        self.assertEqual(poolctl.UNIT_FILE.stat().st_mtime_ns, first)

    def test_system_unit_uses_multi_user_target(self):
        poolctl._write_unit(True)
        self.assertIn("WantedBy=multi-user.target", poolctl.SYSTEM_UNIT_FILE.read_text())

    def test_manual_start_hint_names_the_checkout(self):
        with mock.patch("builtins.print"), mock.patch("sys.stderr"):
            self.assertEqual(poolctl._print_manual_start(), 2)

    def test_install_without_systemd_explains_instead_of_failing_silently(self):
        with mock.patch.object(poolctl, "_systemd_available", return_value=False), \
             mock.patch.object(poolctl.os, "geteuid", return_value=1000), \
             mock.patch.object(poolctl, "resolve_vibe_key", return_value="mstrl_" + "x" * 39), \
             mock.patch("builtins.print"), mock.patch("sys.stderr"), \
             mock.patch.object(poolctl, "_systemctl") as systemctl:
            self.assertEqual(poolctl.cmd_install(mock.Mock(key=None, force=True, system=False)), 2)
        systemctl.assert_not_called()

    def test_install_writes_the_unit_and_starts_the_service(self):
        with mock.patch.object(poolctl, "_systemd_available", return_value=True), \
             mock.patch.object(poolctl, "resolve_vibe_key", return_value="mstrl_" + "x" * 39), \
             mock.patch.object(poolctl, "_systemctl") as systemctl, \
             mock.patch.object(poolctl, "_health", return_value=True), \
             mock.patch.object(poolctl, "cmd_status", return_value=0), \
             mock.patch("builtins.print"):
            self.assertEqual(poolctl.cmd_install(mock.Mock(key=None, force=True, system=False)), 0)
        self.assertTrue(poolctl.UNIT_FILE.exists())
        calls = [call.args for call in systemctl.call_args_list]
        self.assertIn(("enable", poolctl.SERVICE), calls)
        self.assertIn(("restart", poolctl.SERVICE), calls)


class TestStatus(PoolctlTestCase):
    def test_down_gateway_returns_nonzero(self):
        with mock.patch.object(poolctl, "_get_json", return_value=(0, {"error": "refused"})):
            self.assertEqual(poolctl.cmd_status(mock.Mock()), 1)

    def test_up_gateway_prints_remaining_budget(self):
        def fake(path):
            if path == "/pool/status":
                return 200, {"serving": ["vibe"]}
            if path == "/quota":
                return 200, {
                    "subscription": {"plan_name": "EDU", "payg_enabled": False},
                    "budget": {
                        "vibe_budget": {"usage_percentage": 10.0,
                                        "initial_budget": 150.0, "reset_at": "2026-12-01"},
                        "api_budget": {"usage_percentage": 25.0,
                                       "initial_budget": 15.0, "reset_at": "2026-12-01"},
                    },
                }
            return 200, {"data": [{"id": "m1"}]}
        with mock.patch.object(poolctl, "_get_json", side_effect=fake), \
             mock.patch("builtins.print") as printed:
            self.assertEqual(poolctl.cmd_status(mock.Mock()), 0)
        output = " ".join(str(call.args[0]) for call in printed.call_args_list)
        self.assertIn("135.00", output)  # 90% of $150 left
        self.assertIn("11.25", output)   # 75% of $15 left


if __name__ == "__main__":
    unittest.main()
