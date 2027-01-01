"""Unit tests for consolidated Python modules in better-anonymity (multitor, transports, network_snapshot)."""
from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from better_anonymity import multitor, network_snapshot, transports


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

    def test_multitor_tor_data_dir_is_0700(self) -> None:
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
                bridge_mode="none",
                bridge_lines=[],
                transport_plugin_line=None,
            )
            runtime = multitor.RuntimeOptions(
                count=1, socks_base=19050, control_base=19051, privoxy_base=18118,
                use_privoxy=False, bridge_file=None, pluggable_transport="none",
                anonymity_level=next(iter(multitor.ANONYMITY_PROFILES)), exit_nodes=[], exclude_nodes=[],
                strict_nodes=False, dns_port_base=19053, enable_dnsport=False,
                custom_tor_options=[], transport_plugin_path=None,
            )
            multitor.write_instance_files(cfg, runtime, None)
            mode = stat.S_IMODE(os.stat(cfg.tor_data_dir).st_mode)
            self.assertEqual(mode, 0o700)

    def test_transports_classification(self) -> None:
        self.assertEqual(transports.normalize_transport_name("meek-lite"), "meek_lite")
        self.assertEqual(transports.classify_bridge_line("Bridge snowflake 192.0.2.3:80 ..."), "snowflake")
        self.assertEqual(transports.classify_bridge_line("obfs4 1.2.3.4:443 ..."), "obfs4")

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


if __name__ == "__main__":
    unittest.main()
