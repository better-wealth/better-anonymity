#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import configparser
import hashlib
import hmac
import json
import os
import plistlib
import pwd
import re
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote

APP_NAME = "anonsurf"
LABEL = "org.anonsurf.tor"
ANCHOR_NAME = "org.anonsurf"
CONFIG_DIR = Path("/usr/local/etc/anonsurf")
CONFIG_FILE = CONFIG_DIR / "config.ini"
STATE_FILE = CONFIG_DIR / "state.json"
TORRC_PATH = CONFIG_DIR / "torrc"
PF_ANCHOR_PATH = Path(f"/etc/pf.anchors/{ANCHOR_NAME}")
PLIST_PATH = Path(f"/Library/LaunchDaemons/{LABEL}.plist")
PF_CONF_PATH = Path("/etc/pf.conf")
LOG_DIR = Path("/usr/local/var/log/anonsurf")
DATA_DIR = Path("/usr/local/var/lib/anonsurf/tor")
STDOUT_LOG = LOG_DIR / "tor.stdout.log"
STDERR_LOG = LOG_DIR / "tor.stderr.log"
TOR_LOG = LOG_DIR / "tor.log"
TOR_SOCKS_PORT = 9050
TOR_CONTROL_PORT = 9051
TOR_TRANS_PORT = 9040
TOR_DNS_PORT = 9053
CHECK_TOR_URL = "https://check.torproject.org/api/ip"
PF_MARKER_BEGIN = "# >>> anonsurf >>>"
PF_MARKER_END = "# <<< anonsurf <<<"
JSON_MODE = False


BRIDGE_PATTERNS: dict[str, dict[str, Any]] = {
    "obfs4": {"hint": "obfs4 IP:PORT FINGERPRINT cert=... iat-mode=0", "regex": re.compile(r"^obfs4\s+[\d.a-f:]+:\d+\s+[A-F0-9]{40}", re.IGNORECASE)},
    "snowflake": {"hint": "snowflake IP:PORT FINGERPRINT url=https://...", "regex": re.compile(r"^snowflake\s+", re.IGNORECASE)},
    "vanilla": {"hint": "IP:PORT [FINGERPRINT]", "regex": re.compile(r"^[\d.a-f:]+:\d+", re.IGNORECASE)},
    "meek": {"hint": "meek_lite IP:PORT FINGERPRINT url=https://...", "regex": re.compile(r"^meek", re.IGNORECASE)},
}


DEFAULT_CONFIG_TEXT = """# macOS anonsurf desktop config
#
# This file is used by the Electron control plane and the backend CLI.
# Profiles override base settings using section.option keys.
# Policy sections support destination-based preview and PF generation hints.

[general]
default_profile = default
transparent_tcp = false
force_takeover = false
set_dns = true
set_socks_proxy = true
check_url = https://check.torproject.org/api/ip

[bridges]
enabled = false
transport = obfs4
client_transport_plugin =
bridge =
    # obfs4 198.51.100.10:443 FINGERPRINT cert=... iat-mode=0

[policy:lan-bypass]
mode = all
bypass =
    10.0.0.0/8
    172.16.0.0/12
    192.168.0.0/16
    127.0.0.0/8
    169.254.0.0/16
torify =

[policy:selective-demo]
mode = selective
bypass =
    10.0.0.0/8
    172.16.0.0/12
    192.168.0.0/16
torify =
    check.torproject.org
    api.ipify.org

[profile:default]
description = Default SOCKS takeover profile
general.transparent_tcp = false
general.force_takeover = false
policy.active = lan-bypass

[profile:transparent]
description = Experimental PF transparent mode
general.transparent_tcp = true
general.force_takeover = false
policy.active = lan-bypass

[profile:bridged]
description = Use bridge lines from the bridges section
general.transparent_tcp = false
general.force_takeover = false
bridges.enabled = true
policy.active = selective-demo
"""


class AnonsurfError(RuntimeError):
    pass


@dataclass
class PolicyPreset:
    name: str
    mode: str = "all"
    bypass_entries: list[str] = field(default_factory=list)
    torify_entries: list[str] = field(default_factory=list)
    bypass_targets: list[str] = field(default_factory=list)
    torify_targets: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class EffectiveConfig:
    config_path: str
    profile_name: str
    default_profile: str
    transparent_tcp: bool
    force_takeover: bool
    set_dns: bool
    set_socks_proxy: bool
    bridge_enabled: bool
    bridge_transport: str
    bridge_lines: list[str]
    client_transport_plugin: str
    policy_name: str
    policy: PolicyPreset | None
    check_url: str


@dataclass
class ValidationReport:
    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class DependencyStatus:
    formula: str
    binary: str
    installed: bool
    resolved_path: str | None
    required_for: str


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def run(*cmd: str, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(cmd), check=check, text=True, capture_output=capture)


def info(message: str) -> None:
    if not JSON_MODE:
        print(f"[+] {message}")


def warn(message: str) -> None:
    if not JSON_MODE:
        print(f"[!] {message}", file=sys.stderr)


def success(command: str, *, message: str = "", data: Any | None = None, warnings: list[str] | None = None) -> dict[str, Any]:
    return {
        "ok": True,
        "command": command,
        "timestamp": now_iso(),
        "message": message,
        "warnings": warnings or [],
        "data": data,
    }


def failure(command: str, message: str, *, error_type: str = "error", details: Any | None = None) -> dict[str, Any]:
    return {
        "ok": False,
        "command": command,
        "timestamp": now_iso(),
        "message": message,
        "warnings": [],
        "error": {
            "type": error_type,
            "message": message,
            "details": details,
        },
    }


def stream_emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def require_root() -> None:
    if os.geteuid() != 0:
        raise AnonsurfError("This command must be run as root, e.g. with sudo.")


def parse_bool(value: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off", ""}:
        return False
    raise AnonsurfError(f"Invalid boolean value: {value}")


def parse_multiline(value: str) -> list[str]:
    return [line.strip() for line in value.splitlines() if line.strip() and not line.strip().startswith("#")]


def optional_binary(name: str) -> str | None:
    candidates = [
        shutil.which(name),
        f"/opt/homebrew/bin/{name}",
        f"/usr/local/bin/{name}",
        f"/usr/bin/{name}",
        f"/bin/{name}",
        f"/usr/sbin/{name}",
        f"/sbin/{name}",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    return None


def find_binary(name: str) -> str:
    candidate = optional_binary(name)
    if candidate:
        return candidate
    raise AnonsurfError(f"Could not find '{name}'. Install it first.")


def current_console_user() -> str:
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user and sudo_user != "root":
        return sudo_user
    try:
        cp = run("stat", "-f", "%Su", "/dev/console", capture=True)
        user = cp.stdout.strip()
        if user and user != "root":
            return user
    except Exception:
        pass
    user = os.environ.get("USER", "")
    if user and user != "root":
        return user
    raise AnonsurfError("Could not determine a non-root console user. Re-run with sudo from your user session or pass --tor-user.")


def ensure_dir(path: Path, owner: str | None = None, mode: int = 0o755) -> None:
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(mode)
    if owner is not None:
        entry = pwd.getpwnam(owner)
        os.chown(path, entry.pw_uid, entry.pw_gid)


def chown_recursive(path: Path, owner: str) -> None:
    entry = pwd.getpwnam(owner)
    os.chown(path, entry.pw_uid, entry.pw_gid)
    if path.is_dir():
        for base, dirs, files in os.walk(path):
            for dirname in dirs:
                os.chown(Path(base, dirname), entry.pw_uid, entry.pw_gid)
            for filename in files:
                os.chown(Path(base, filename), entry.pw_uid, entry.pw_gid)


def load_state() -> dict[str, Any]:
    if not STATE_FILE.exists():
        return default_state()
    try:
        return json.loads(STATE_FILE.read_text())
    except json.JSONDecodeError:
        return default_state()
    except PermissionError as exc:
        raise AnonsurfError(
            f"Permission denied reading saved state file: {STATE_FILE}. The file may have been created with root-only permissions by an earlier build. "
            "Grant Terminal/Electron the required permissions or repair the file ownership."
        ) from exc
    except OSError as exc:
        raise AnonsurfError(f"Could not read saved state file: {STATE_FILE}: {exc}") from exc


def save_state(state: dict[str, Any]) -> None:
    ensure_dir(CONFIG_DIR, mode=0o755)
    try:
        STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
        STATE_FILE.chmod(0o644)
    except PermissionError as exc:
        raise AnonsurfError(
            f"Permission denied writing saved state file: {STATE_FILE}. "
            "Re-run with sudo. This file must remain readable by the unprivileged status process."
        ) from exc
    except OSError as exc:
        raise AnonsurfError(f"Could not write saved state file: {STATE_FILE}: {exc}") from exc


def default_state() -> dict[str, Any]:
    return {
        "initialized": False,
        "active": False,
        "tor_user": None,
        "transparent_tcp": False,
        "profile_name": "default",
        "last_action": None,
        "services": {},
        "paths": {
            "config_dir": str(CONFIG_DIR),
            "config_file": str(CONFIG_FILE),
            "torrc": str(TORRC_PATH),
            "plist": str(PLIST_PATH),
            "pf_anchor": str(PF_ANCHOR_PATH),
            "data_dir": str(DATA_DIR),
            "stdout_log": str(STDOUT_LOG),
            "stderr_log": str(STDERR_LOG),
            "tor_log": str(TOR_LOG),
        },
    }


def ensure_default_config(force: bool = False) -> None:
    ensure_dir(CONFIG_DIR, mode=0o755)
    if CONFIG_FILE.exists() and not force:
        return
    CONFIG_FILE.write_text(DEFAULT_CONFIG_TEXT)
    CONFIG_FILE.chmod(0o644)


def read_parser() -> configparser.ConfigParser:
    ensure_default_config(force=False)
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    parser.read(CONFIG_FILE)
    return parser


def resolve_destination_entries(entries: list[str]) -> tuple[list[str], list[str]]:
    import ipaddress

    targets: list[str] = []
    warnings: list[str] = []
    seen: set[str] = set()
    for item in entries:
        entry = item.strip()
        if not entry:
            continue
        try:
            network = ipaddress.ip_network(entry, strict=False)
            canonical = str(network)
            if canonical not in seen:
                seen.add(canonical)
                targets.append(canonical)
            continue
        except ValueError:
            pass
        try:
            infos = socket.getaddrinfo(entry, None, socket.AF_INET, socket.SOCK_STREAM)
        except socket.gaierror:
            warnings.append(f"Could not resolve destination entry: {entry}")
            continue
        for info_item in infos:
            ip = info_item[4][0]
            if ip not in seen:
                seen.add(ip)
                targets.append(ip)
    return targets, warnings


def profile_names(parser: configparser.ConfigParser) -> list[str]:
    return sorted(section.split(":", 1)[1] for section in parser.sections() if section.startswith("profile:"))


def policy_names(parser: configparser.ConfigParser) -> list[str]:
    return sorted(section.split(":", 1)[1] for section in parser.sections() if section.startswith("policy:"))


def get_profile_overrides(parser: configparser.ConfigParser, requested_profile: str | None) -> tuple[str, dict[tuple[str, str], str], str]:
    default_profile = parser.get("general", "default_profile", fallback="default").strip() or "default"
    chosen = (requested_profile or default_profile).strip() or default_profile
    section = f"profile:{chosen}"
    if not parser.has_section(section):
        raise AnonsurfError(f"Requested profile does not exist: {chosen}")
    overrides: dict[tuple[str, str], str] = {}
    description = parser.get(section, "description", fallback="").strip()
    for key, value in parser.items(section):
        if key == "description":
            continue
        if "." not in key:
            raise AnonsurfError(f"Invalid profile key '{key}' in [{section}]. Use section.option form.")
        target_section, option = key.split(".", 1)
        overrides[(target_section.strip(), option.strip())] = value
    return chosen, overrides, description


def effective_value(parser: configparser.ConfigParser, overrides: dict[tuple[str, str], str], section: str, option: str, default: str = "") -> str:
    if (section, option) in overrides:
        return overrides[(section, option)].strip()
    return parser.get(section, option, fallback=default).strip()


def parse_policy(parser: configparser.ConfigParser, name: str) -> PolicyPreset:
    section = f"policy:{name}"
    if not parser.has_section(section):
        raise AnonsurfError(f"Requested policy does not exist: {name}")
    bypass_entries = parse_multiline(parser.get(section, "bypass", fallback=""))
    torify_entries = parse_multiline(parser.get(section, "torify", fallback=""))
    bypass_targets, bypass_warnings = resolve_destination_entries(bypass_entries)
    torify_targets, torify_warnings = resolve_destination_entries(torify_entries)
    return PolicyPreset(
        name=name,
        mode=parser.get(section, "mode", fallback="all").strip().lower() or "all",
        bypass_entries=bypass_entries,
        torify_entries=torify_entries,
        bypass_targets=bypass_targets,
        torify_targets=torify_targets,
        warnings=bypass_warnings + torify_warnings,
    )


def load_effective_config(
    requested_profile: str | None = None,
    *,
    config_text: str | None = None,
) -> tuple[EffectiveConfig, ValidationReport, dict[str, Any]]:
    if config_text is not None:
        parser = configparser.ConfigParser(interpolation=None)
        parser.optionxform = str
        try:
            parser.read_string(config_text)
        except configparser.Error as exc:
            raise AnonsurfError(f"Config parse error: {exc}") from exc
        raw_config = config_text
    else:
        parser = read_parser()
        raw_config = CONFIG_FILE.read_text(errors="replace") if CONFIG_FILE.exists() else ""
    chosen, overrides, description = get_profile_overrides(parser, requested_profile)
    policy_name = effective_value(parser, overrides, "policy", "active", "").strip() or effective_value(parser, overrides, "general", "policy", "lan-bypass") or "lan-bypass"
    bridge_lines = parse_multiline(effective_value(parser, overrides, "bridges", "bridge", ""))
    policy = parse_policy(parser, policy_name) if policy_name else None
    cfg = EffectiveConfig(
        config_path=str(CONFIG_FILE),
        profile_name=chosen,
        default_profile=parser.get("general", "default_profile", fallback="default").strip() or "default",
        transparent_tcp=parse_bool(effective_value(parser, overrides, "general", "transparent_tcp", "false")),
        force_takeover=parse_bool(effective_value(parser, overrides, "general", "force_takeover", "false")),
        set_dns=parse_bool(effective_value(parser, overrides, "general", "set_dns", "true")),
        set_socks_proxy=parse_bool(effective_value(parser, overrides, "general", "set_socks_proxy", "true")),
        bridge_enabled=parse_bool(effective_value(parser, overrides, "bridges", "enabled", "false")),
        bridge_transport=effective_value(parser, overrides, "bridges", "transport", "obfs4") or "obfs4",
        bridge_lines=bridge_lines,
        client_transport_plugin=effective_value(parser, overrides, "bridges", "client_transport_plugin", ""),
        policy_name=policy_name,
        policy=policy,
        check_url=effective_value(parser, overrides, "general", "check_url", CHECK_TOR_URL) or CHECK_TOR_URL,
    )

    errors: list[str] = []
    warnings: list[str] = []
    if cfg.bridge_enabled and not cfg.bridge_lines:
        errors.append("Bridge support is enabled for the active profile, but no bridge lines are configured.")
    if cfg.bridge_enabled and cfg.bridge_transport.lower() == "obfs4":
        plugin = cfg.client_transport_plugin.strip() or optional_binary("obfs4proxy")
        if not plugin:
            warnings.append("obfs4 bridges are enabled but obfs4proxy was not found in a standard location.")
    if cfg.policy is not None:
        warnings.extend(cfg.policy.warnings)
        if cfg.policy.mode not in {"all", "selective"}:
            errors.append(f"Policy '{cfg.policy.name}' has invalid mode '{cfg.policy.mode}'.")
        if cfg.policy.mode == "selective" and not cfg.policy.torify_targets:
            errors.append(f"Policy '{cfg.policy.name}' is selective but has no resolvable torify destinations.")
        if cfg.policy.mode == "all" and cfg.policy.torify_targets:
            warnings.append(f"Policy '{cfg.policy.name}' is in all mode, so torify targets are ignored.")
    if cfg.transparent_tcp and not cfg.policy:
        warnings.append("Transparent PF mode is enabled without an active policy. Only the generic redirect rules will apply.")
    if cfg.set_dns:
        warnings.append("general.set_dns currently sets system DNS to 127.0.0.1. Verify your DNS posture carefully on macOS.")

    metadata = {
        "profiles": [
            {
                "name": name,
                "description": parser.get(f"profile:{name}", "description", fallback="").strip(),
            }
            for name in profile_names(parser)
        ],
        "policies": policy_names(parser),
        "selected_profile_description": description,
        "raw_config": raw_config,
    }
    return cfg, ValidationReport(ok=not errors, errors=errors, warnings=warnings), metadata


def active_network_services() -> list[str]:
    if not optional_binary("networksetup"):
        return []
    cp = run("networksetup", "-listallnetworkservices", capture=True, check=False)
    services = []
    for line in cp.stdout.splitlines():
        line = line.strip()
        if not line or line.startswith("An asterisk") or line.startswith("*"):
            continue
        services.append(line)
    return services


def get_dns_servers(service: str) -> list[str]:
    cp = run("networksetup", "-getdnsservers", service, capture=True, check=False)
    out = cp.stdout.strip()
    if not out or "There aren't any DNS Servers set" in out:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def set_dns_servers(service: str, servers: list[str]) -> None:
    if servers:
        run("networksetup", "-setdnsservers", service, *servers)
    else:
        run("networksetup", "-setdnsservers", service, "empty")


def parse_colon_kv(text: str) -> dict[str, str]:
    parsed = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        parsed[key.strip()] = value.strip()
    return parsed


def get_socks_proxy(service: str) -> dict[str, str]:
    cp = run("networksetup", "-getsocksfirewallproxy", service, capture=True, check=False)
    return parse_colon_kv(cp.stdout)


def set_socks_proxy(service: str, host: str, port: int) -> None:
    run("networksetup", "-setsocksfirewallproxy", service, host, str(port))
    run("networksetup", "-setsocksfirewallproxystate", service, "on")


def disable_socks_proxy(service: str) -> None:
    run("networksetup", "-setsocksfirewallproxystate", service, "off")


def snapshot_network_state(services: list[str]) -> dict[str, Any]:
    return {
        service: {
            "dns": get_dns_servers(service),
            "socks": get_socks_proxy(service),
        }
        for service in services
    }


def restore_network_state(snapshot: dict[str, Any]) -> None:
    for service, state in snapshot.items():
        set_dns_servers(service, state.get("dns", []))
        socks = state.get("socks", {})
        enabled = socks.get("Enabled", "No").lower() in {"yes", "1", "on", "true"}
        if enabled:
            run(
                "networksetup",
                "-setsocksfirewallproxy",
                service,
                socks.get("Server", "127.0.0.1"),
                socks.get("Port", str(TOR_SOCKS_PORT)),
            )
            run("networksetup", "-setsocksfirewallproxystate", service, "on")
        else:
            disable_socks_proxy(service)


def verify_no_enabled_socks_proxy(services: list[str], force: bool) -> None:
    enabled = []
    for service in services:
        socks = get_socks_proxy(service)
        if socks.get("Enabled", "No").lower() in {"yes", "1", "on", "true"}:
            enabled.append(service)
    if enabled and not force:
        raise AnonsurfError(
            "Refusing to overwrite existing SOCKS proxy settings on: "
            + ", ".join(enabled)
            + ". Use --force if you want this script to take them over temporarily."
        )


def write_torrc(tor_user: str, cfg: EffectiveConfig) -> None:
    ensure_dir(CONFIG_DIR, mode=0o755)
    ensure_dir(LOG_DIR, owner=tor_user, mode=0o755)
    ensure_dir(DATA_DIR, owner=tor_user, mode=0o700)
    bridge_block = ""
    if cfg.bridge_enabled and cfg.bridge_lines:
        plugin_path = cfg.client_transport_plugin.strip() or optional_binary("obfs4proxy") or ""
        plugin_line = f"ClientTransportPlugin {cfg.bridge_transport} exec {plugin_path}\n" if plugin_path else ""
        bridge_block = (
            f"\nUseBridges 1\n"
            f"{plugin_line}"
            + "\n".join(f"Bridge {line}" if not line.startswith("Bridge ") else line for line in cfg.bridge_lines)
            + "\n"
        )
    content = f"""# Generated by {APP_NAME}
DataDirectory {DATA_DIR}
Log notice file {TOR_LOG}

ClientOnly 1
AvoidDiskWrites 1

SocksPort 127.0.0.1:{TOR_SOCKS_PORT}
ControlPort 127.0.0.1:{TOR_CONTROL_PORT}
CookieAuthentication 1
TransPort 127.0.0.1:{TOR_TRANS_PORT}
DNSPort 127.0.0.1:{TOR_DNS_PORT}

AutomapHostsOnResolve 1
VirtualAddrNetworkIPv4 10.192.0.0/10
{bridge_block}"""
    TORRC_PATH.write_text(content)
    TORRC_PATH.chmod(0o644)


def write_plist(tor_user: str) -> None:
    tor_bin = find_binary("tor")
    plist: dict[str, Any] = {
        "Label": LABEL,
        "ProgramArguments": [tor_bin, "-f", str(TORRC_PATH)],
        "RunAtLoad": True,
        "KeepAlive": True,
        "UserName": tor_user,
        "WorkingDirectory": str(CONFIG_DIR),
        "StandardOutPath": str(STDOUT_LOG),
        "StandardErrorPath": str(STDERR_LOG),
    }
    with PLIST_PATH.open("wb") as handle:
        plistlib.dump(plist, handle)
    PLIST_PATH.chmod(0o644)


def ensure_pf_conf_anchor() -> None:
    if not PF_CONF_PATH.exists():
        raise AnonsurfError(f"Missing PF config: {PF_CONF_PATH}")
    block = (
        f"{PF_MARKER_BEGIN}\n"
        f"anchor \"{ANCHOR_NAME}\"\n"
        f"load anchor \"{ANCHOR_NAME}\" from \"{PF_ANCHOR_PATH}\"\n"
        f"{PF_MARKER_END}\n"
    )
    existing = PF_CONF_PATH.read_text()
    if PF_MARKER_BEGIN in existing and PF_MARKER_END in existing:
        return
    PF_CONF_PATH.write_text(existing.rstrip() + "\n\n" + block)


def write_pf_anchor(tor_user: str, cfg: EffectiveConfig) -> None:
    PF_ANCHOR_PATH.write_text(render_pf_anchor_text(tor_user, cfg))
    PF_ANCHOR_PATH.chmod(0o644)


def pf_reload_main_ruleset() -> None:
    run("pfctl", "-f", str(PF_CONF_PATH))
    run("pfctl", "-E")


def pf_flush_anchor() -> None:
    run("pfctl", "-a", ANCHOR_NAME, "-F", "all", check=False)


def bootstrap_tor_plist() -> None:
    run("launchctl", "bootout", "system", str(PLIST_PATH), check=False)
    run("launchctl", "bootstrap", "system", str(PLIST_PATH))
    run("launchctl", "enable", f"system/{LABEL}", check=False)
    run("launchctl", "kickstart", "-k", f"system/{LABEL}")


def stop_tor_job() -> None:
    run("launchctl", "bootout", "system", str(PLIST_PATH), check=False)


def wait_for_port(host: str, port: int, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(1.0)
        try:
            sock.connect((host, port))
            return True
        except Exception:
            time.sleep(0.5)
        finally:
            try:
                sock.close()
            except Exception:
                pass
    return False


def read_control_reply(sock: socket.socket) -> list[str]:
    buffer = b""
    lines: list[str] = []
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buffer += chunk
        while b"\r\n" in buffer:
            line, buffer = buffer.split(b"\r\n", 1)
            decoded = line.decode("utf-8", errors="replace")
            lines.append(decoded)
            if len(decoded) >= 4 and decoded[:3].isdigit() and decoded[3] == " ":
                return lines
    return lines


def control_command(sock: socket.socket, command: str) -> list[str]:
    sock.sendall(command.encode("utf-8") + b"\r\n")
    lines = read_control_reply(sock)
    if not lines or not lines[-1].startswith("250 "):
        raise AnonsurfError(f"Tor control command failed: {command!r} -> {lines}")
    return lines


def parse_protocolinfo(lines: list[str]) -> tuple[set[str], Path]:
    methods: set[str] = set()
    cookie_file: Path | None = None
    for line in lines:
        if "AUTH METHODS=" not in line:
            continue
        auth_part = line.split("AUTH METHODS=", 1)[1]
        if " COOKIEFILE=" in auth_part:
            methods_part, cookie_part = auth_part.split(" COOKIEFILE=", 1)
        else:
            methods_part, cookie_part = auth_part, ""
        methods = {item.strip() for item in methods_part.split(",") if item.strip()}
        if cookie_part:
            cookie_file = Path(unquote(cookie_part.strip().strip('"')))
    if not methods:
        raise AnonsurfError("Could not parse Tor control authentication methods.")
    if cookie_file is None:
        cookie_file = DATA_DIR / "control_auth_cookie"
    return methods, cookie_file


def tor_control_connect() -> socket.socket:
    if not wait_for_port("127.0.0.1", TOR_CONTROL_PORT, timeout=20.0):
        raise AnonsurfError(f"Timed out waiting for 127.0.0.1:{TOR_CONTROL_PORT}")
    sock = socket.create_connection(("127.0.0.1", TOR_CONTROL_PORT), timeout=5.0)
    protocolinfo = control_command(sock, "PROTOCOLINFO 1")
    methods, cookie_file = parse_protocolinfo(protocolinfo)
    cookie = cookie_file.read_bytes()
    if len(cookie) != 32:
        raise AnonsurfError(f"Unexpected cookie length in {cookie_file}: {len(cookie)} bytes")
    if "SAFECOOKIE" in methods:
        client_nonce = os.urandom(32)
        challenge_reply = control_command(sock, f"AUTHCHALLENGE SAFECOOKIE {client_nonce.hex()}")
        server_hash: str | None = None
        server_nonce: str | None = None
        for line in challenge_reply:
            if line.startswith("250 AUTHCHALLENGE"):
                for part in line.split()[2:]:
                    if part.startswith("SERVERHASH="):
                        server_hash = part.split("=", 1)[1]
                    elif part.startswith("SERVERNONCE="):
                        server_nonce = part.split("=", 1)[1]
        if not server_hash or not server_nonce:
            raise AnonsurfError(f"Could not parse AUTHCHALLENGE reply: {challenge_reply}")
        server_nonce_bytes = bytes.fromhex(server_nonce)
        expected_server_hash = hmac.new(
            b"Tor safe cookie authentication server-to-controller hash",
            cookie + client_nonce + server_nonce_bytes,
            hashlib.sha256,
        ).hexdigest().upper()
        if expected_server_hash != server_hash.upper():
            raise AnonsurfError("SAFECOOKIE server hash verification failed.")
        controller_hash = hmac.new(
            b"Tor safe cookie authentication controller-to-server hash",
            cookie + client_nonce + server_nonce_bytes,
            hashlib.sha256,
        ).hexdigest()
        control_command(sock, f"AUTHENTICATE {controller_hash}")
        return sock
    if "COOKIE" in methods:
        control_command(sock, f"AUTHENTICATE {cookie.hex()}")
        return sock
    raise AnonsurfError(f"Tor control port does not expose SAFECOOKIE or COOKIE auth: {methods}")


def newnym() -> None:
    sock = tor_control_connect()
    try:
        control_command(sock, "SIGNAL NEWNYM")
    finally:
        sock.close()


def launchd_status() -> dict[str, Any]:
    if not optional_binary("launchctl"):
        return {"loaded": False, "returncode": 127, "raw": "launchctl not available on this host."}
    cp = run("launchctl", "print", f"system/{LABEL}", capture=True, check=False)
    return {
        "loaded": cp.returncode == 0,
        "returncode": cp.returncode,
        "raw": (cp.stdout if cp.stdout.strip() else cp.stderr).strip(),
    }


def pf_status() -> dict[str, Any]:
    if not optional_binary("pfctl"):
        return {"nat": "", "rules": "", "info": "pfctl not available on this host.", "anchor_present": False}
    nat = run("pfctl", "-a", ANCHOR_NAME, "-s", "nat", capture=True, check=False)
    rules = run("pfctl", "-a", ANCHOR_NAME, "-s", "rules", capture=True, check=False)
    info_cp = run("pfctl", "-s", "info", capture=True, check=False)
    return {
        "nat": nat.stdout.strip(),
        "rules": rules.stdout.strip(),
        "info": info_cp.stdout.strip(),
        "anchor_present": ANCHOR_NAME in (rules.stdout + nat.stdout + info_cp.stdout),
    }


def run_curl_via_tor(check_url: str) -> dict[str, Any] | None:
    curl = shutil.which("curl")
    if not curl:
        return None
    cp = run(
        curl,
        "--silent",
        "--show-error",
        "--max-time",
        "20",
        "--socks5-hostname",
        f"127.0.0.1:{TOR_SOCKS_PORT}",
        check_url,
        capture=True,
        check=False,
    )
    if cp.returncode != 0:
        return {"error": cp.stderr.strip() or cp.stdout.strip()}
    try:
        return json.loads(cp.stdout)
    except json.JSONDecodeError:
        return {"raw": cp.stdout.strip()}


def listener_snapshot(timeout: float = 0.5) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for port, name in [
        (TOR_SOCKS_PORT, "socks"),
        (TOR_CONTROL_PORT, "control"),
        (TOR_DNS_PORT, "dns"),
        (TOR_TRANS_PORT, "transparent"),
    ]:
        result[name] = {
            "port": port,
            "reachable": wait_for_port("127.0.0.1", port, timeout=timeout),
        }
    return result


def network_services_snapshot() -> list[dict[str, Any]]:
    snapshot = []
    for service in active_network_services():
        snapshot.append({"name": service, "dns": get_dns_servers(service), "socks": get_socks_proxy(service)})
    return snapshot


def tail_text(path: Path, lines: int) -> dict[str, Any]:
    if not path.exists():
        return {"path": str(path), "exists": False, "tail": []}
    content = path.read_text(errors="replace").splitlines()
    return {
        "path": str(path),
        "exists": True,
        "size": path.stat().st_size,
        "tail": content[-lines:],
    }


def dependency_snapshot() -> dict[str, Any]:
    required = [
        DependencyStatus("tor", "tor", bool(optional_binary("tor")), optional_binary("tor"), "Core Tor daemon"),
        DependencyStatus("obfs4proxy", "obfs4proxy", bool(optional_binary("obfs4proxy")), optional_binary("obfs4proxy"), "Bridge transport"),
        DependencyStatus("curl", "curl", bool(optional_binary("curl")), optional_binary("curl"), "Verification"),
        DependencyStatus("pfctl", "pfctl", bool(optional_binary("pfctl")), optional_binary("pfctl"), "PF rules"),
        DependencyStatus("networksetup", "networksetup", bool(optional_binary("networksetup")), optional_binary("networksetup"), "Proxy takeover"),
        DependencyStatus("launchctl", "launchctl", bool(optional_binary("launchctl")), optional_binary("launchctl"), "Service management"),
    ]
    brew = optional_binary("brew")
    return {
        "brew_path": brew,
        "all_installed": all(item.installed for item in required if item.formula in {"tor", "curl", "pfctl", "networksetup", "launchctl"}),
        "items": [asdict(item) for item in required],
    }


def config_snapshot(requested_profile: str | None = None) -> dict[str, Any]:
    cfg, report, metadata = load_effective_config(requested_profile=requested_profile)
    state = load_state()
    return {
        "paths": state.get("paths", default_state()["paths"]),
        "config_path": str(CONFIG_FILE),
        "config_exists": CONFIG_FILE.exists(),
        "raw_config": metadata["raw_config"],
        "profiles": metadata["profiles"],
        "policies": metadata["policies"],
        "selected_profile_description": metadata["selected_profile_description"],
        "effective_config": {
            **asdict(cfg),
            "policy": asdict(cfg.policy) if cfg.policy else None,
        },
        "validation": asdict(report),
        "state": state,
        "torrc": TORRC_PATH.read_text(errors="replace") if TORRC_PATH.exists() else "",
        "pf_anchor": PF_ANCHOR_PATH.read_text(errors="replace") if PF_ANCHOR_PATH.exists() else "",
        "plist_exists": PLIST_PATH.exists(),
        "pf_conf_contains_anchor": PF_CONF_PATH.exists() and PF_MARKER_BEGIN in PF_CONF_PATH.read_text(errors="replace"),
    }


def status_snapshot(requested_profile: str | None = None) -> dict[str, Any]:
    state = load_state()
    cfg, _, _ = load_effective_config(requested_profile=requested_profile)
    listeners = listener_snapshot()
    tor_check = run_curl_via_tor(cfg.check_url) if listeners["socks"]["reachable"] else None
    services = network_services_snapshot()
    return {
        "summary": {
            "initialized": bool(state.get("initialized")),
            "active": bool(state.get("active")),
            "tor_user": state.get("tor_user"),
            "transparent_tcp": bool(state.get("transparent_tcp")),
            "profile_name": state.get("profile_name") or cfg.profile_name,
            "socks_listener": listeners["socks"]["reachable"],
            "control_listener": listeners["control"]["reachable"],
            "tor_is_tor": bool(tor_check.get("IsTor")) if isinstance(tor_check, dict) and "IsTor" in tor_check else None,
            "tor_ip": tor_check.get("IP") if isinstance(tor_check, dict) else None,
        },
        "state": state,
        "listeners": listeners,
        "launchd": launchd_status(),
        "pf": pf_status(),
        "network_services": services,
        "tor_check": tor_check,
        "effective_config": {
            **asdict(cfg),
            "policy": asdict(cfg.policy) if cfg.policy else None,
        },
    }


def verify_snapshot(requested_profile: str | None = None) -> dict[str, Any]:
    snapshot = status_snapshot(requested_profile=requested_profile)
    issues: list[str] = []
    warnings: list[str] = []
    summary = snapshot["summary"]
    listeners = snapshot["listeners"]
    if summary["active"] and not listeners["socks"]["reachable"]:
        issues.append("Anonsurf is marked active but the Tor SOCKS listener is not reachable.")
    if summary["active"] and not snapshot["launchd"]["loaded"]:
        issues.append("Anonsurf is marked active but the launchd job is not loaded.")
    if summary["transparent_tcp"]:
        warnings.append("PF transparent mode is enabled. Treat it as experimental on macOS and verify carefully.")
        if not snapshot["pf"]["anchor_present"]:
            issues.append("Transparent PF mode is enabled but the PF anchor does not appear to be active.")
    if isinstance(snapshot["tor_check"], dict) and snapshot["tor_check"].get("IsTor") is False:
        issues.append("Tor check reported IsTor=false for the SOCKS-routed curl check.")
    return {
        "health": {"ok": not issues, "issue_count": len(issues), "warning_count": len(warnings)},
        "issues": issues,
        "warnings": warnings,
        "snapshot": snapshot,
    }


def pfcheck_snapshot(requested_profile: str | None = None) -> dict[str, Any]:
    cfg, report, _ = load_effective_config(requested_profile=requested_profile)
    status = pf_status()
    checks = {
        "pf_conf_has_anchor_block": PF_CONF_PATH.exists() and PF_MARKER_BEGIN in PF_CONF_PATH.read_text(errors="replace"),
        "anchor_file_exists": PF_ANCHOR_PATH.exists(),
        "anchor_present_runtime": status["anchor_present"],
        "transparent_mode_requested": cfg.transparent_tcp,
        "policy_name": cfg.policy_name,
    }
    return {
        "checks": checks,
        "pf_status": status,
        "effective_config": {**asdict(cfg), "policy": asdict(cfg.policy) if cfg.policy else None},
        "validation": asdict(report),
    }


def logs_snapshot(lines: int) -> dict[str, Any]:
    return {
        "files": {
            "tor_log": tail_text(TOR_LOG, lines),
            "stdout_log": tail_text(STDOUT_LOG, lines),
            "stderr_log": tail_text(STDERR_LOG, lines),
        }
    }


def validate_config_text(raw_text: str, requested_profile: str | None = None) -> tuple[configparser.ConfigParser, EffectiveConfig, ValidationReport, dict[str, Any]]:
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    try:
        parser.read_string(raw_text)
    except configparser.Error as exc:
        raise AnonsurfError(f"Config parse error: {exc}") from exc
    if not parser.has_section("general"):
        raise AnonsurfError("Config must contain a [general] section.")
    if not any(section.startswith("profile:") for section in parser.sections()):
        raise AnonsurfError("Config must define at least one [profile:<name>] section.")

    cfg, report, metadata = load_effective_config(requested_profile=requested_profile, config_text=raw_text)
    return parser, cfg, report, metadata


def decode_inline_text(inline_base64: str, *, subject: str) -> str:
    try:
        return base64.b64decode(inline_base64).decode("utf-8")
    except Exception as exc:
        raise AnonsurfError(f"Invalid inline {subject} payload: {exc}") from exc


def read_text_source(*, subject: str, file_path: str = "", inline_base64: str = "") -> tuple[str, str]:
    if bool(file_path) == bool(inline_base64):
        raise AnonsurfError(f"Provide exactly one of --file or --inline-base64 for {subject}.")
    if file_path:
        source = Path(file_path).expanduser()
        if not source.exists():
            raise AnonsurfError(f"{subject.capitalize()} source file does not exist: {source}")
        return source.read_text(errors="replace"), str(source)
    return decode_inline_text(inline_base64, subject=subject), "inline"


def normalize_bridge_transport(value: str) -> str:
    normalized = value.strip().lower()
    if normalized in {"obfs4", "snowflake", "vanilla", "meek"}:
        return normalized
    return "obfs4"


def validate_bridge_lines_text(raw_text: str, transport: str) -> dict[str, Any]:
    normalized_transport = normalize_bridge_transport(transport)
    pattern = BRIDGE_PATTERNS[normalized_transport]
    source_lines = parse_multiline(raw_text)
    normalized_lines: list[str] = []
    seen: set[str] = set()
    for line in source_lines:
        if line not in seen:
            seen.add(line)
            normalized_lines.append(line)
    issues: list[str] = []
    if not normalized_lines:
        issues.append("No bridge lines provided.")
    for index, line in enumerate(normalized_lines, start=1):
        if not pattern["regex"].search(line):
            issues.append(f"Line {index} does not match {pattern['hint']}")
    return {
        "ok": not issues,
        "transport": normalized_transport,
        "hint": pattern["hint"],
        "normalizedLines": normalized_lines,
        "validCount": len(normalized_lines) if not issues else 0,
        "issues": issues,
    }


def render_pf_anchor_text(tor_user: str, cfg: EffectiveConfig) -> str:
    if not cfg.transparent_tcp:
        return f"# Generated by {APP_NAME}\n# Transparent PF mode is disabled.\n"
    tor_uid = pwd.getpwnam(tor_user).pw_uid
    lines = [
        f"# Generated by {APP_NAME}",
        f'tor_uid = "{tor_uid}"',
        f'trans_port = "{TOR_TRANS_PORT}"',
        f'dns_port = "{TOR_DNS_PORT}"',
        'table <localnets> const { 127.0.0.0/8, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16, 224.0.0.0/4 }',
        "",
        "set skip on lo0",
        "pass out quick proto { tcp, udp } user $tor_uid to any",
        "pass out quick to <localnets>",
    ]
    if cfg.policy and cfg.policy.bypass_targets:
        rendered = ", ".join(cfg.policy.bypass_targets)
        lines.append(f"table <anonsurf_bypass> const {{ {rendered} }}")
        lines.append("pass out quick to <anonsurf_bypass>")
    if cfg.policy and cfg.policy.mode == "selective" and cfg.policy.torify_targets:
        rendered = ", ".join(cfg.policy.torify_targets)
        lines.extend(
            [
                f"table <anonsurf_torify> const {{ {rendered} }}",
                'rdr pass on ! lo0 inet proto udp from any to <anonsurf_torify> port 53 -> 127.0.0.1 port $dns_port',
                'rdr pass on ! lo0 inet proto tcp from any to <anonsurf_torify> port 53 -> 127.0.0.1 port $dns_port',
                'rdr pass on ! lo0 inet proto tcp from any to <anonsurf_torify> -> 127.0.0.1 port $trans_port',
            ]
        )
    else:
        lines.extend(
            [
                'rdr pass on ! lo0 inet proto udp from any to any port 53 -> 127.0.0.1 port $dns_port',
                'rdr pass on ! lo0 inet proto tcp from any to any port 53 -> 127.0.0.1 port $dns_port',
                'rdr pass on ! lo0 inet proto tcp from any to any -> 127.0.0.1 port $trans_port',
            ]
        )
    return "\n".join(lines) + "\n"


def load_effective_config_from_args(args: argparse.Namespace) -> tuple[EffectiveConfig, ValidationReport, dict[str, Any], str | None]:
    inline_payload = getattr(args, "inline_base64", "")
    file_path = getattr(args, "file", "")
    if file_path or inline_payload:
        raw_text, _ = read_text_source(subject="config", file_path=file_path, inline_base64=inline_payload)
        _, cfg, report, metadata = validate_config_text(raw_text, requested_profile=args.profile)
        return cfg, report, metadata, raw_text
    cfg, report, metadata = load_effective_config(requested_profile=args.profile)
    return cfg, report, metadata, None


def do_config_save(args: argparse.Namespace) -> dict[str, Any]:
    require_root()
    raw_text, _ = read_text_source(
        subject="config",
        file_path=getattr(args, "file", ""),
        inline_base64=getattr(args, "inline_base64", ""),
    )
    _, cfg, report, _ = validate_config_text(raw_text, requested_profile=args.profile)
    if report.errors:
        return failure(
            "config-save",
            "Config validation failed.",
            error_type="validation_error",
            details={
                "validation": asdict(report),
                "effective_config": {**asdict(cfg), "policy": asdict(cfg.policy) if cfg.policy else None},
            },
        )
    ensure_dir(CONFIG_DIR, mode=0o755)
    CONFIG_FILE.write_text(raw_text if raw_text.endswith("\n") else raw_text + "\n")
    CONFIG_FILE.chmod(0o644)
    return success(
        "config-save",
        message="Config file updated.",
        data=config_snapshot(requested_profile=cfg.profile_name),
        warnings=report.warnings,
    )


def do_config_init(args: argparse.Namespace) -> dict[str, Any]:
    require_root()
    ensure_default_config(force=args.force)
    return success("config-init", message="Config file prepared.", data=config_snapshot(requested_profile=args.profile))


def do_config(args: argparse.Namespace) -> dict[str, Any]:
    return success("config", message="Config snapshot collected.", data=config_snapshot(requested_profile=args.profile))


def do_config_validate(args: argparse.Namespace) -> dict[str, Any]:
    cfg, report, _, _ = load_effective_config_from_args(args)
    data = {"effective_config": {**asdict(cfg), "policy": asdict(cfg.policy) if cfg.policy else None}, "validation": asdict(report)}
    if report.errors:
        return failure("config-validate", "Config validation failed.", error_type="validation_error", details=data)
    return success("config-validate", message="Config validation passed.", data=data, warnings=report.warnings)


def do_policy_show(args: argparse.Namespace) -> dict[str, Any]:
    cfg, report, _ = load_effective_config(requested_profile=args.profile)
    if not cfg.policy:
        raise AnonsurfError("No active policy found for the selected profile.")
    data = {"policy": asdict(cfg.policy), "profile_name": cfg.profile_name, "validation": asdict(report)}
    return success("policy-show", message="Policy preview collected.", data=data, warnings=report.warnings)


def do_import_bridges(args: argparse.Namespace) -> dict[str, Any]:
    require_root()
    raw_text, source_label = read_text_source(
        subject="bridge lines",
        file_path=getattr(args, "file", ""),
        inline_base64=getattr(args, "lines_base64", ""),
    )
    parser = read_parser()
    current_transport = parser.get("bridges", "transport", fallback="obfs4")
    transport = normalize_bridge_transport(getattr(args, "transport", "") or current_transport)
    validation = validate_bridge_lines_text(raw_text, transport)
    if not validation["ok"]:
        return failure(
            "import-bridges",
            "Bridge validation failed.",
            error_type="validation_error",
            details=validation,
        )
    bridge_lines = validation["normalizedLines"]
    if not parser.has_section("bridges"):
        parser.add_section("bridges")
    existing = [] if args.replace else parse_multiline(parser.get("bridges", "bridge", fallback=""))
    merged: list[str] = []
    seen: set[str] = set()
    for line in [*existing, *bridge_lines]:
        if line not in seen:
            seen.add(line)
            merged.append(line)
    parser.set("bridges", "transport", transport)
    parser.set("bridges", "bridge", "\n" + "\n".join(f"    {line}" for line in merged) if merged else "")
    with CONFIG_FILE.open("w") as handle:
        parser.write(handle)
    return success(
        "import-bridges",
        message=f"Imported {len(bridge_lines)} bridge line(s).",
        data={
            "source": source_label,
            "transport": transport,
            "imported_count": len(bridge_lines),
            "total_count": len(merged),
            "validation": validation,
            "config": config_snapshot(requested_profile=args.profile),
        },
    )


def do_deps(args: argparse.Namespace) -> dict[str, Any]:
    snapshot = dependency_snapshot()
    if args.install_missing:
        brew = optional_binary("brew")
        if not brew:
            raise AnonsurfError("Homebrew was not found. Install Homebrew first.")
        formulas = [item["formula"] for item in snapshot["items"] if item["formula"] in {"tor", "obfs4proxy"} and not item["installed"]]
        if formulas:
            run(brew, "install", *formulas)
            snapshot = dependency_snapshot()
    return success("deps", message="Dependency snapshot collected.", data=snapshot)


def do_init(args: argparse.Namespace) -> dict[str, Any]:
    require_root()
    ensure_default_config(force=False)
    cfg, report, _ = load_effective_config(requested_profile=args.profile)
    if report.errors:
        raise AnonsurfError("Config validation failed. Run config-validate and fix the active profile first.")
    find_binary("tor")
    find_binary("networksetup")
    find_binary("pfctl")
    find_binary("launchctl")
    tor_user = args.tor_user or current_console_user()
    pwd.getpwnam(tor_user)
    ensure_dir(CONFIG_DIR, mode=0o755)
    ensure_dir(LOG_DIR, owner=tor_user, mode=0o755)
    ensure_dir(DATA_DIR, owner=tor_user, mode=0o700)
    write_torrc(tor_user, cfg)
    write_plist(tor_user)
    write_pf_anchor(tor_user, cfg)
    ensure_pf_conf_anchor()
    chown_recursive(LOG_DIR, tor_user)
    chown_recursive(DATA_DIR, tor_user)
    state = default_state()
    state["initialized"] = True
    state["tor_user"] = tor_user
    state["transparent_tcp"] = cfg.transparent_tcp
    state["profile_name"] = cfg.profile_name
    state["last_action"] = {"command": "init", "timestamp": now_iso()}
    state["effective_config"] = {**asdict(cfg), "policy": asdict(cfg.policy) if cfg.policy else None}
    save_state(state)
    return success("init", message="Backend initialized.", data=status_snapshot(requested_profile=cfg.profile_name), warnings=report.warnings)


def do_start(args: argparse.Namespace) -> dict[str, Any]:
    require_root()
    ensure_default_config(force=False)
    cfg, report, _ = load_effective_config(requested_profile=args.profile)
    if report.errors:
        raise AnonsurfError("Config validation failed. Run config-validate and fix the active profile first.")
    state = load_state()
    if not state.get("initialized"):
        raise AnonsurfError("Not initialized yet. Run: sudo ./anonsurf.py init")
    services = active_network_services()
    verify_no_enabled_socks_proxy(services, force=args.force or cfg.force_takeover)
    snapshot = snapshot_network_state(services)
    state["services"] = snapshot
    state["active"] = True
    state["profile_name"] = cfg.profile_name
    state["transparent_tcp"] = cfg.transparent_tcp
    state["last_action"] = {"command": "start", "timestamp": now_iso()}
    state["effective_config"] = {**asdict(cfg), "policy": asdict(cfg.policy) if cfg.policy else None}
    save_state(state)
    bootstrap_tor_plist()
    if not wait_for_port("127.0.0.1", TOR_SOCKS_PORT, timeout=30.0):
        raise AnonsurfError("Timed out waiting for Tor SOCKS port.")
    if not wait_for_port("127.0.0.1", TOR_CONTROL_PORT, timeout=30.0):
        raise AnonsurfError("Timed out waiting for Tor control port.")
    for service in services:
        if cfg.set_dns:
            set_dns_servers(service, ["127.0.0.1"])
        if cfg.set_socks_proxy:
            set_socks_proxy(service, "127.0.0.1", TOR_SOCKS_PORT)
    if cfg.transparent_tcp:
        write_pf_anchor(state["tor_user"], cfg)
        pf_reload_main_ruleset()
    else:
        pf_flush_anchor()
    return success("start", message="Anonsurf started.", data=status_snapshot(requested_profile=cfg.profile_name), warnings=report.warnings)


def do_stop(args: argparse.Namespace) -> dict[str, Any]:
    require_root()
    state = load_state()
    if not state.get("initialized"):
        raise AnonsurfError("Not initialized yet. Run: sudo ./anonsurf.py init")
    snapshot = state.get("services", {})
    if snapshot:
        restore_network_state(snapshot)
    pf_flush_anchor()
    stop_tor_job()
    state["active"] = False
    state["services"] = {}
    state["last_action"] = {"command": "stop", "timestamp": now_iso()}
    save_state(state)
    return success("stop", message="Anonsurf stopped.", data=status_snapshot(requested_profile=args.profile))


def _stream_status_json(requested_profile: str | None, interval: float) -> int:
    stream_emit({"event": "stream_started", "stream": "status", "profile": requested_profile or None})
    try:
        while True:
            stream_emit({
                "event": "status_snapshot",
                "timestamp": now_iso(),
                "data": status_snapshot(requested_profile=requested_profile),
            })
            time.sleep(interval)
    except KeyboardInterrupt:
        return 0


def _stream_logs_json(lines: int, interval: float) -> int:
    stream_emit({"event": "stream_started", "stream": "logs", "lines": lines})
    try:
        while True:
            stream_emit({
                "event": "logs_snapshot",
                "timestamp": now_iso(),
                "data": logs_snapshot(lines),
            })
            time.sleep(interval)
    except KeyboardInterrupt:
        return 0


def do_status(args: argparse.Namespace) -> dict[str, Any] | int:
    if getattr(args, "json_stream", False):
        return _stream_status_json(args.profile, args.interval)
    return success("status", message="Status snapshot collected.", data=status_snapshot(requested_profile=args.profile))


def do_newnym(args: argparse.Namespace) -> dict[str, Any]:
    newnym()
    return success("newnym", message="Requested fresh Tor circuits.", data=status_snapshot(requested_profile=args.profile))


def do_verify(args: argparse.Namespace) -> dict[str, Any]:
    data = verify_snapshot(requested_profile=args.profile)
    return success("verify", message="Verification snapshot collected.", data=data, warnings=data["warnings"])


def do_logs(args: argparse.Namespace) -> dict[str, Any] | int:
    if getattr(args, "json_stream", False):
        return _stream_logs_json(args.lines, args.interval)
    data = logs_snapshot(args.lines)
    return success("logs", message="Log tails collected.", data=data)


def do_pfcheck(args: argparse.Namespace) -> dict[str, Any]:
    cfg, report, _, _ = load_effective_config_from_args(args)
    status = pf_status()
    tor_user = getattr(args, "tor_user", "") or current_console_user()
    generated_anchor = ""
    try:
        generated_anchor = render_pf_anchor_text(tor_user, cfg)
    except Exception:
        generated_anchor = ""
    data = {
        "checks": {
            "pf_conf_has_anchor_block": PF_CONF_PATH.exists() and PF_MARKER_BEGIN in PF_CONF_PATH.read_text(errors="replace"),
            "anchor_file_exists": PF_ANCHOR_PATH.exists(),
            "anchor_present_runtime": status["anchor_present"],
            "transparent_mode_requested": cfg.transparent_tcp,
            "policy_name": cfg.policy_name,
        },
        "pf_status": status,
        "generated_anchor": generated_anchor,
        "effective_config": {**asdict(cfg), "policy": asdict(cfg.policy) if cfg.policy else None},
        "validation": asdict(report),
    }
    if report.errors:
        return failure("pfcheck", "PF verification blocked by config validation errors.", error_type="validation_error", details=data)
    return success("pfcheck", message="PF verification collected.", data=data, warnings=report.warnings)


def do_pf_apply(args: argparse.Namespace) -> dict[str, Any]:
    require_root()
    cfg, report, _, _ = load_effective_config_from_args(args)
    tor_user = getattr(args, "tor_user", "") or current_console_user()
    pwd.getpwnam(tor_user)
    data = {
        "effective_config": {**asdict(cfg), "policy": asdict(cfg.policy) if cfg.policy else None},
        "validation": asdict(report),
    }
    if report.errors:
        return failure("pf-apply", "PF apply blocked by config validation errors.", error_type="validation_error", details=data)
    find_binary("pfctl")
    write_pf_anchor(tor_user, cfg)
    ensure_pf_conf_anchor()
    if cfg.transparent_tcp:
        pf_reload_main_ruleset()
        message = "PF rules applied from generated state."
    else:
        pf_flush_anchor()
        message = "PF anchor flushed because transparent mode is disabled."
    pf_data = pfcheck_snapshot(requested_profile=cfg.profile_name)
    pf_data["generated_anchor"] = PF_ANCHOR_PATH.read_text(errors="replace") if PF_ANCHOR_PATH.exists() else ""
    return success("pf-apply", message=message, data=pf_data, warnings=report.warnings)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="macOS anonsurf backend with a structured JSON control plane.")
    parser.add_argument("--json", action="store_true", help="Emit a structured JSON envelope suitable for Electron IPC.")
    parser.add_argument("--profile", default="", help="Optional config profile name.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_config_init = sub.add_parser("config-init", help="Write the default config file if missing.")
    p_config_init.add_argument("--force", action="store_true", help="Overwrite the existing config file.")
    p_config_init.set_defaults(func=do_config_init)

    p_config = sub.add_parser("config", help="Show backend config files and effective profile state.")
    p_config.set_defaults(func=do_config)

    p_config_save = sub.add_parser("config-save", help="Validate and replace the backend config file from a source file or inline payload.")
    p_config_save_group = p_config_save.add_mutually_exclusive_group(required=True)
    p_config_save_group.add_argument("--file", help="Path to the config file content to install.")
    p_config_save_group.add_argument("--inline-base64", help="Base64-encoded config.ini content to install.")
    p_config_save.set_defaults(func=do_config_save)

    p_validate = sub.add_parser("config-validate", help="Validate the effective profile or a provided config payload.")
    p_validate_group = p_validate.add_mutually_exclusive_group(required=False)
    p_validate_group.add_argument("--file", help="Path to a config.ini file to validate without saving.")
    p_validate_group.add_argument("--inline-base64", help="Base64-encoded config.ini content to validate without saving.")
    p_validate.set_defaults(func=do_config_validate)

    p_policy = sub.add_parser("policy-show", help="Show the resolved active policy.")
    p_policy.set_defaults(func=do_policy_show)

    p_import = sub.add_parser("import-bridges", help="Import bridge lines from a file or inline payload.")
    p_import_group = p_import.add_mutually_exclusive_group(required=True)
    p_import_group.add_argument("--file", help="Path to a bridge text file.")
    p_import_group.add_argument("--lines-base64", help="Base64-encoded bridge lines to import directly.")
    p_import.add_argument("--replace", action="store_true", help="Replace existing bridge lines.")
    p_import.add_argument("--transport", default="", help="Optional bridge transport override.")
    p_import.set_defaults(func=do_import_bridges)

    p_deps = sub.add_parser("deps", help="Show dependency status and optionally install missing Homebrew formulas.")
    p_deps.add_argument("--install-missing", action="store_true", help="Install missing Homebrew formulas where applicable.")
    p_deps.set_defaults(func=do_deps)

    p_init = sub.add_parser("init", help="Write config, LaunchDaemon plist, and PF anchor.")
    p_init.add_argument("--tor-user", help="User account that should run the Tor process.")
    p_init.set_defaults(func=do_init)

    p_start = sub.add_parser("start", help="Start Tor and apply DNS/SOCKS settings.")
    p_start.add_argument("--force", action="store_true", help="Allow take over of existing SOCKS proxy settings.")
    p_start.set_defaults(func=do_start)

    p_stop = sub.add_parser("stop", help="Restore network settings and stop Tor.")
    p_stop.set_defaults(func=do_stop)

    p_status = sub.add_parser("status", help="Show saved state plus live launchd/pf/network status.")
    p_status.add_argument("--json-stream", action="store_true", help="Emit newline-delimited JSON status snapshots.")
    p_status.add_argument("--interval", type=float, default=5.0, help="Seconds between status snapshots when --json-stream is enabled.")
    p_status.set_defaults(func=do_status)

    p_newnym = sub.add_parser("newnym", help="Ask Tor for fresh circuits.")
    p_newnym.set_defaults(func=do_newnym)

    p_verify = sub.add_parser("verify", help="Run listener, proxy, and Tor checks.")
    p_verify.set_defaults(func=do_verify)

    p_logs = sub.add_parser("logs", help="Tail backend log files.")
    p_logs.add_argument("--lines", type=int, default=80, help="Number of trailing lines to return per log file.")
    p_logs.add_argument("--json-stream", action="store_true", help="Emit newline-delimited JSON log snapshots.")
    p_logs.add_argument("--interval", type=float, default=4.0, help="Seconds between log snapshots when --json-stream is enabled.")
    p_logs.set_defaults(func=do_logs)

    p_pf_apply = sub.add_parser("pf-apply", help="Apply PF rules from the live or provided generated config state.")
    p_pf_apply_group = p_pf_apply.add_mutually_exclusive_group(required=False)
    p_pf_apply_group.add_argument("--file", help="Path to a config.ini file to apply PF rules from without saving.")
    p_pf_apply_group.add_argument("--inline-base64", help="Base64-encoded config.ini content to apply PF rules from without saving.")
    p_pf_apply.add_argument("--tor-user", help="Optional tor user override for PF generation.")
    p_pf_apply.set_defaults(func=do_pf_apply)

    p_pf = sub.add_parser("pfcheck", help="Collect PF verification details from the live or provided generated config state.")
    p_pf_group = p_pf.add_mutually_exclusive_group(required=False)
    p_pf_group.add_argument("--file", help="Path to a config.ini file to inspect PF generation for without saving.")
    p_pf_group.add_argument("--inline-base64", help="Base64-encoded config.ini content to inspect PF generation for without saving.")
    p_pf.set_defaults(func=do_pfcheck)

    return parser


def main() -> int:
    global JSON_MODE
    parser = build_parser()
    args = parser.parse_args()
    JSON_MODE = bool(args.json)
    try:
        response = args.func(args)
        if JSON_MODE:
            print(json.dumps(response, indent=2, sort_keys=True))
        else:
            print(json.dumps(response.get("data"), indent=2, sort_keys=True))
        return 0
    except KeyboardInterrupt:
        response = failure(getattr(args, "command", "unknown"), "Interrupted.", error_type="keyboard_interrupt")
        if JSON_MODE:
            print(json.dumps(response, indent=2, sort_keys=True))
        else:
            warn("Interrupted.")
        return 130
    except subprocess.CalledProcessError as exc:
        cmd = " ".join(str(part) for part in exc.cmd)
        message = f"Command failed ({exc.returncode}): {cmd}"
        details = {"stdout": (exc.stdout or "").strip(), "stderr": (exc.stderr or "").strip()}
        response = failure(getattr(args, "command", "unknown"), message, error_type="subprocess_error", details=details)
        if JSON_MODE:
            print(json.dumps(response, indent=2, sort_keys=True))
        else:
            warn(message)
        return exc.returncode or 1
    except AnonsurfError as exc:
        response = failure(getattr(args, "command", "unknown"), str(exc), error_type="anonsurf_error")
        if JSON_MODE:
            print(json.dumps(response, indent=2, sort_keys=True))
        else:
            warn(str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
