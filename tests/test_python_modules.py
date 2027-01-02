"""Unit tests for consolidated Python modules in better-anonymity (multitor, transports, network_snapshot)."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from better_anonymity import multitor, network_snapshot, system_routing, transports


class TestConsolidatedPythonModules(unittest.TestCase):
    def test_multitor_pac_escapes_hostile_strings(self) -> None:
        policy = multitor.PolicyConfig(
            bypass_domains=['example.com"; alert(1); //'],
            rules=[],
            default_target=None,
        )
        pac = multitor.build_pac(policy, [])
        self.assertIn('\\"; alert(1); //', pac)
        self.assertNotIn('host === "example.com"; alert(1)', pac)

    def test_multitor_tor_data_dir_is_0700_and_absolute_control_port_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            cfg = multitor.InstanceConfig(
                idx=0,
                name="tor0",
                socks_port=19050,
                control_port=19051,
                dns_port=None,
                privoxy_port=None,
                tor_dir=str(base / "tor0"),
                tor_data_dir=str(base / "tor0" / "data"),
                torrc_path=str(base / "tor0" / "torrc"),
                tor_log_path=str(base / "tor0" / "tor.log"),
                tor_pid_path=str(base / "tor0" / "tor.pid"),
                privoxy_conf_path=None,
                privoxy_log_path=None,
                privoxy_pid_path=None,
                bridge_mode=False,
                bridge_lines=[],
                transport_plugin_line=None,
            )
            runtime = multitor.RuntimeOptions(
                count=1, socks_base=19050, control_base=19051, privoxy_base=18118,
                use_privoxy=False, bridge_file=None, pluggable_transport=None,
                anonymity_level=next(iter(multitor.ANONYMITY_PROFILES)), exit_nodes=None, exclude_nodes=None,
                strict_nodes=False, dns_port_base=19053, enable_dnsport=False,
                custom_tor_options={}, transport_plugin_path=None,
            )
            multitor.write_instance_files(cfg, runtime, None)
            mode = stat.S_IMODE(os.stat(cfg.tor_data_dir).st_mode)
            self.assertEqual(mode, 0o700)
            torrc_mode = stat.S_IMODE(os.stat(cfg.torrc_path).st_mode)
            self.assertEqual(torrc_mode, 0o600)
            torrc_text = Path(cfg.torrc_path).read_text(encoding="utf-8")
            self.assertIn(f"ControlPortWriteToFile {Path(cfg.tor_dir) / 'control_port.txt'}", torrc_text)

    def test_transports_classification_and_inspect(self) -> None:
        self.assertEqual(transports.normalize_transport_name("meek-lite"), "meek_lite")
        self.assertEqual(transports.classify_bridge_line("Bridge snowflake 192.0.2.3:80 ..."), "snowflake")
        self.assertEqual(transports.classify_bridge_line("obfs4 1.2.3.4:443 ..."), "obfs4")
        discovered = transports.inspect_transports()
        self.assertIn("obfs4", discovered)
        self.assertIn("snowflake", discovered)
        self.assertIn("meek_lite", discovered)

    def test_network_snapshot_preserves_active_and_uses_0600(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "net.json"
            s1 = network_snapshot.save_snapshot(state, services={"Wi-Fi": {"dns": ["1.1.1.1"]}})
            self.assertEqual(s1["status"], "saved")
            self.assertEqual(stat.S_IMODE(os.stat(state).st_mode), 0o600)
            # Second save must NOT clobber active original snapshot
            s2 = network_snapshot.save_snapshot(state, services={"Wi-Fi": {"dns": ["127.0.0.1"]}})
            self.assertEqual(s2["status"], "preserved")
            self.assertEqual(s2["services"]["Wi-Fi"]["dns"], ["1.1.1.1"])
            r = network_snapshot.restore_snapshot(state, dry_run=True)
            self.assertEqual(r["restored"], 1)

    def test_network_snapshot_restore_keeps_active_on_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "net.json"
            network_snapshot.save_snapshot(state, services={"Wi-Fi": {"dns": ["1.1.1.1"]}})
            with mock.patch.object(network_snapshot, "_run_networksetup", return_value=(1, "", "permission denied")):
                res = network_snapshot.restore_snapshot(state, dry_run=False)
            self.assertEqual(res["status"], "failed")
            self.assertTrue(res["errors"])
            doc = json.loads(state.read_text(encoding="utf-8"))
            self.assertTrue(doc["active"])
            self.assertEqual(stat.S_IMODE(os.stat(state).st_mode), 0o600)

    def test_system_routing_validate_config_in_memory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sentinel = Path(td) / "config.ini"
            with mock.patch.object(system_routing, "CONFIG_FILE", sentinel):
                parser, cfg, report, _meta = system_routing.validate_config_text(
                    system_routing.DEFAULT_CONFIG_TEXT
                )
                self.assertTrue(parser.has_section("general"))
                self.assertIsNotNone(cfg)
                self.assertIsNotNone(report)
                self.assertFalse(sentinel.exists())
        with self.assertRaises(system_routing.AnonsurfError):
            system_routing.validate_config_text("[profile:default]\n")

    def test_cli_smoke_multitor_transports_net_snapshot(self) -> None:
        cli = str(REPO_ROOT / "bin" / "better-anonymity")

        res_multitor = subprocess.run([cli, "multitor", "--help"], capture_output=True, text=True, check=False)
        self.assertEqual(res_multitor.returncode, 0, res_multitor.stderr)
        self.assertIn("better-anonymity multitor", res_multitor.stdout)

        res_routing = subprocess.run([cli, "routing", "--help"], capture_output=True, text=True, check=False)
        self.assertEqual(res_routing.returncode, 0, res_routing.stderr)
        self.assertIn("status", res_routing.stdout)

        res_transports = subprocess.run([cli, "transports"], capture_output=True, text=True, check=False)
        self.assertEqual(res_transports.returncode, 0, res_transports.stderr)
        parsed = json.loads(res_transports.stdout)
        self.assertIn("obfs4", parsed)

        with tempfile.TemporaryDirectory() as td:
            state_path = str(Path(td) / "snap.json")
            res_status = subprocess.run(
                [cli, "net-snapshot", "status", "--state", state_path],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(res_status.returncode, 0, res_status.stderr)
            self.assertEqual(json.loads(res_status.stdout).get("active"), False)

            res_restore_dry = subprocess.run(
                [cli, "net-snapshot", "restore", "--dry-run", "--state", state_path],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(res_restore_dry.returncode, 0, res_restore_dry.stderr)
            self.assertEqual(json.loads(res_restore_dry.stdout).get("status"), "missing")


if __name__ == "__main__":
    unittest.main()
