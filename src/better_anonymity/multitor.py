#!/usr/bin/env python3
from __future__ import annotations

import argparse
import contextlib
import json
import os
import plistlib
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

APP_NAME = "multitor-macos"
APP_SUPPORT = Path.home() / "Library" / "Application Support" / APP_NAME
INSTANCES_DIR = APP_SUPPORT / "instances"
STATE_FILE = APP_SUPPORT / "state.json"
LAUNCH_AGENTS_DIR = Path.home() / "Library" / "LaunchAgents"

DEFAULT_BREW_PREFIXES = ["/opt/homebrew", "/usr/local"]
DEFAULT_TOR_CANDIDATES = [
    "/opt/homebrew/bin/tor",
    "/usr/local/bin/tor",
]
DEFAULT_PRIVOXY_CANDIDATES = [
    "/opt/homebrew/bin/privoxy",
    "/usr/local/bin/privoxy",
]
DEFAULT_OBFS4_CANDIDATES = [
    "/opt/homebrew/bin/obfs4proxy",
    "/usr/local/bin/obfs4proxy",
]
DEFAULT_NYX_CANDIDATES = [
    "/opt/homebrew/bin/nyx",
    "/usr/local/bin/nyx",
]

VERIFY_URLS = [
    "https://check.torproject.org/api/ip",
    "https://icanhazip.com",
]

ANONYMITY_PROFILES = {
    "performance": {
        "MaxCircuitDirtiness": "180",
        "NewCircuitPeriod": "90",
        "SafeLogging": "0",
        "ClientOnly": "1",
        "AvoidDiskWrites": "1",
        "WarnUnsafeSocks": "1",
        "SocksPortFlags": "IPv6Traffic PreferIPv6 KeepAliveIsolateSOCKSAuth",
        "ConnectionPadding": "auto",
        "ReducedConnectionPadding": "1",
    },
    "balanced": {
        "MaxCircuitDirtiness": "60",
        "NewCircuitPeriod": "30",
        "SafeLogging": "1",
        "ClientOnly": "1",
        "AvoidDiskWrites": "1",
        "WarnUnsafeSocks": "1",
        "SocksPortFlags": "IPv6Traffic PreferIPv6 KeepAliveIsolateSOCKSAuth",
        "ConnectionPadding": "auto",
        "ReducedConnectionPadding": "0",
    },
    "max": {
        "MaxCircuitDirtiness": "30",
        "NewCircuitPeriod": "15",
        "SafeLogging": "1",
        "ClientOnly": "1",
        "AvoidDiskWrites": "1",
        "WarnUnsafeSocks": "1",
        "SocksPortFlags": "IPv6Traffic PreferIPv6 KeepAliveIsolateSOCKSAuth",
        "ConnectionPadding": "1",
        "ReducedConnectionPadding": "0",
    },
}

ADVANCED_TOR_DEFAULTS = {
    "CookieAuthentication": "1",
    "DormantCanceledByStartup": "1",
    "UseMicrodescriptors": "auto",
    "ClientUseIPv6": "1",
    "ClientPreferIPv6ORPort": "auto",
    "ClientPreferIPv6DirPort": "auto",
    "HardwareAccel": "1",
    "FetchDirInfoEarly": "1",
    "FetchDirInfoExtraEarly": "1",
    "FetchUselessDescriptors": "0",
    "DisableNetwork": "0",
}


class CLIError(RuntimeError):
    pass


@dataclass
class BinaryPaths:
    tor: str
    privoxy: str | None
    obfs4proxy: str | None
    nyx: str | None
    brew: str | None


@dataclass
class RuntimeOptions:
    count: int
    socks_base: int
    control_base: int
    privoxy_base: int
    use_privoxy: bool
    bridge_file: str | None
    pluggable_transport: str | None
    anonymity_level: str
    exit_nodes: str | None
    exclude_nodes: str | None
    strict_nodes: bool
    dns_port_base: int | None
    enable_dnsport: bool
    custom_tor_options: dict[str, str]
    transport_plugin_path: str | None


@dataclass
class InstanceOverride:
    name: str
    anonymity_level: str | None = None
    use_privoxy: bool | None = None
    bridge_file: str | None = None
    pluggable_transport: str | None = None
    exit_nodes: str | None = None
    exclude_nodes: str | None = None
    strict_nodes: bool | None = None
    custom_tor_options: dict[str, str] = field(default_factory=dict)
    role: str | None = None
    notes: str | None = None


@dataclass
class PolicyTarget:
    instance: str
    protocol: str = "http"  # http or socks5
    export_name: str | None = None


@dataclass
class PolicyRule:
    name: str
    target: PolicyTarget
    apps: list[str] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    notes: str | None = None


@dataclass
class PolicyConfig:
    rules: list[PolicyRule] = field(default_factory=list)
    default_target: PolicyTarget | None = None
    bypass_domains: list[str] = field(default_factory=list)


@dataclass
class InstanceConfig:
    idx: int
    name: str
    socks_port: int
    control_port: int
    privoxy_port: int | None
    dns_port: int | None
    tor_dir: str
    tor_data_dir: str
    torrc_path: str
    tor_pid_path: str
    tor_log_path: str
    privoxy_conf_path: str | None
    privoxy_pid_path: str | None
    privoxy_log_path: str | None
    bridge_mode: bool
    bridge_lines: list[str]
    transport_plugin_line: str | None
    role: str | None = None
    notes: str | None = None


@dataclass
class AppConfig:
    runtime: RuntimeOptions
    instance_overrides: list[InstanceOverride] = field(default_factory=list)
    policy: PolicyConfig = field(default_factory=PolicyConfig)


EXAMPLE_CONFIG = {
    "runtime": {
        "count": 4,
        "socks_base": 19050,
        "control_base": 19150,
        "privoxy_base": 18110,
        "use_privoxy": True,
        "bridge_file": None,
        "pluggable_transport": None,
        "anonymity_level": "balanced",
        "exit_nodes": None,
        "exclude_nodes": None,
        "strict_nodes": False,
        "dns_port_base": 15353,
        "enable_dnsport": False,
        "custom_tor_options": {
            "LongLivedPorts": "80,443",
        },
        "transport_plugin_path": None,
    },
    "instances": [
        {
            "name": "tor1",
            "role": "general",
            "notes": "Default browsing profile",
            "anonymity_level": "balanced",
        },
        {
            "name": "tor2",
            "role": "research",
            "notes": "Higher isolation for research destinations",
            "anonymity_level": "max",
            "custom_tor_options": {
                "MaxCircuitDirtiness": "20",
            },
        },
        {
            "name": "tor3",
            "role": "stream",
            "notes": "Looser settings for speed-sensitive traffic",
            "anonymity_level": "performance",
        },
    ],
    "policy": {
        "default_target": {
            "instance": "tor1",
            "protocol": "http",
            "export_name": "general_http",
        },
        "bypass_domains": [
            "localhost",
            "127.0.0.1",
            ".local",
        ],
        "rules": [
            {
                "name": "research-sites",
                "target": {
                    "instance": "tor2",
                    "protocol": "http",
                    "export_name": "research_http",
                },
                "domains": [
                    ".propublica.org",
                    ".theintercept.com",
                    ".archive.org",
                ],
                "notes": "Research-oriented destinations use the stricter instance",
            },
            {
                "name": "cli-tools",
                "target": {
                    "instance": "tor3",
                    "protocol": "socks5",
                    "export_name": "cli_socks",
                },
                "apps": [
                    "curl",
                    "python",
                    "httpie",
                ],
                "notes": "CLI traffic uses SOCKS5 env exports",
            },
        ],
    },
}


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def atomic_write_text(path: Path, content: str) -> None:
    ensure_dir(path.parent)
    tmp = path.with_suffix(f"{path.suffix}.tmp")
    tmp.write_text(content)
    tmp.replace(path)


def run(
    cmd: list[str],
    *,
    check: bool = True,
    capture: bool = True,
    cwd: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        check=check,
        cwd=cwd,
        capture_output=capture,
        text=True,
    )


def maybe_run(cmd: list[str]) -> subprocess.CompletedProcess[str] | None:
    try:
        return run(cmd, check=True, capture=True)
    except Exception:
        return None


def is_port_open(host: str, port: int, timeout: float = 0.35) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def wait_for_port(host: str, port: int, timeout: float) -> bool:
    start = time.time()
    while time.time() - start < timeout:
        if is_port_open(host, port):
            return True
        time.sleep(0.2)
    return False


def pid_is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def read_pid(path: Path) -> int | None:
    try:
        return int(path.read_text().strip())
    except Exception:
        return None

def terminate_pid(pid: int, grace: float = 8.0) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    start = time.time()
    while time.time() - start < grace:
        if not pid_is_alive(pid):
            return
        time.sleep(0.2)
    with contextlib.suppress(OSError):
        os.kill(pid, signal.SIGKILL)

def load_state() -> dict[str, Any]:
    return json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}


def save_state(state: dict[str, Any]) -> None:
    atomic_write_text(STATE_FILE, json.dumps(state, indent=2, sort_keys=True) + "\n")


def find_brew() -> str | None:
    if brew := shutil.which("brew"):
        return brew
    for prefix in DEFAULT_BREW_PREFIXES:
        candidate = Path(prefix) / "bin" / "brew"
        if candidate.exists():
            return str(candidate)
    return None


def brew_prefix(brew: str | None) -> str | None:
    if not brew:
        return None
    proc = maybe_run([brew, "--prefix"])
    if not proc:
        return None
    value = proc.stdout.strip()
    return value or None


def find_first_existing(candidates: list[str]) -> str | None:
    return next(
        (
            candidate
            for candidate in candidates
            if candidate and Path(candidate).exists()
        ),
        None,
    )


def detect_binaries() -> BinaryPaths:
    brew = find_brew()
    prefix = brew_prefix(brew)

    tor_candidates = list(DEFAULT_TOR_CANDIDATES)
    privoxy_candidates = list(DEFAULT_PRIVOXY_CANDIDATES)
    obfs4_candidates = list(DEFAULT_OBFS4_CANDIDATES)
    nyx_candidates = list(DEFAULT_NYX_CANDIDATES)

    if prefix:
        tor_candidates.insert(0, str(Path(prefix) / "bin" / "tor"))
        privoxy_candidates.insert(0, str(Path(prefix) / "bin" / "privoxy"))
        obfs4_candidates.insert(0, str(Path(prefix) / "bin" / "obfs4proxy"))
        nyx_candidates.insert(0, str(Path(prefix) / "bin" / "nyx"))

    tor_candidates.append(shutil.which("tor") or "")
    privoxy_candidates.append(shutil.which("privoxy") or "")
    obfs4_candidates.append(shutil.which("obfs4proxy") or "")
    nyx_candidates.append(shutil.which("nyx") or "")

    if tor := find_first_existing(tor_candidates):
        return BinaryPaths(
            tor=tor,
            privoxy=find_first_existing(privoxy_candidates),
            obfs4proxy=find_first_existing(obfs4_candidates),
            nyx=find_first_existing(nyx_candidates),
            brew=brew,
        )
    else:
        raise CLIError("Tor binary not found. Install it with: brew install tor")


def validate_environment(paths: BinaryPaths, *, require_privoxy: bool, require_obfs4: bool) -> list[str]:
    issues: list[str] = []
    if not Path(paths.tor).exists():
        issues.append(f"Tor binary missing: {paths.tor}")
    if require_privoxy and not paths.privoxy:
        issues.append("Privoxy requested but not found. Install it with: brew install privoxy")
    if require_obfs4 and not paths.obfs4proxy:
        issues.append("obfs4proxy required but not found. Install it with: brew install obfs4proxy")
    return issues


def parse_bridge_file(path: Path | None) -> list[str]:
    if not path:
        return []
    if not path.exists():
        raise CLIError(f"Bridge file not found: {path}")
    lines: list[str] = []
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        lines.append(line)
    if not lines:
        raise CLIError(f"Bridge file is empty: {path}")
    return lines


def parse_tor_overrides(items: list[str]) -> dict[str, str]:
    overrides: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise CLIError(f"Invalid --tor-opt value '{item}'. Use KEY=VALUE.")
        key, value = item.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            raise CLIError(f"Invalid empty Tor option in '{item}'")
        overrides[key] = value
    return overrides


def require_clean_port_range(*ports: int | None) -> None:
    for port in ports:
        if port is None:
            continue
        if port < 1024 or port > 65535:
            raise CLIError(f"Invalid port: {port}. Use ports in 1024-65535.")


def load_config_file(path: Path) -> AppConfig:
    if not path.exists():
        raise CLIError(f"Config file not found: {path}")
    try:
        raw = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise CLIError(f"Invalid JSON in config file {path}: {exc}") from exc

    runtime_raw = raw.get("runtime")
    if not isinstance(runtime_raw, dict):
        raise CLIError("Config file must contain a top-level 'runtime' object.")

    try:
        runtime = RuntimeOptions(
            count=int(runtime_raw["count"]),
            socks_base=int(runtime_raw["socks_base"]),
            control_base=int(runtime_raw["control_base"]),
            privoxy_base=int(runtime_raw["privoxy_base"]),
            use_privoxy=bool(runtime_raw["use_privoxy"]),
            bridge_file=runtime_raw.get("bridge_file"),
            pluggable_transport=runtime_raw.get("pluggable_transport"),
            anonymity_level=str(runtime_raw["anonymity_level"]),
            exit_nodes=runtime_raw.get("exit_nodes"),
            exclude_nodes=runtime_raw.get("exclude_nodes"),
            strict_nodes=bool(runtime_raw["strict_nodes"]),
            dns_port_base=(
                int(runtime_raw["dns_port_base"])
                if runtime_raw.get("dns_port_base") is not None
                else None
            ),
            enable_dnsport=bool(runtime_raw["enable_dnsport"]),
            custom_tor_options=dict(runtime_raw.get("custom_tor_options", {})),
            transport_plugin_path=runtime_raw.get("transport_plugin_path"),
        )
    except KeyError as exc:
        raise CLIError(f"Missing required runtime config key: {exc}") from exc

    instance_overrides: list[InstanceOverride] = []
    for item in raw.get("instances", []):
        if not isinstance(item, dict):
            raise CLIError("Each entry in 'instances' must be an object.")
        if "name" not in item:
            raise CLIError("Each instance override must include 'name'.")
        instance_overrides.append(
            InstanceOverride(
                name=str(item["name"]),
                anonymity_level=item.get("anonymity_level"),
                use_privoxy=item.get("use_privoxy"),
                bridge_file=item.get("bridge_file"),
                pluggable_transport=item.get("pluggable_transport"),
                exit_nodes=item.get("exit_nodes"),
                exclude_nodes=item.get("exclude_nodes"),
                strict_nodes=item.get("strict_nodes"),
                custom_tor_options=dict(item.get("custom_tor_options", {})),
                role=item.get("role"),
                notes=item.get("notes"),
            )
        )

    policy_raw = raw.get("policy", {})
    default_target = None
    default_target_raw = policy_raw.get("default_target")
    if default_target_raw:
        default_target = PolicyTarget(
            instance=str(default_target_raw["instance"]),
            protocol=str(default_target_raw.get("protocol", "http")),
            export_name=default_target_raw.get("export_name"),
        )

    rules: list[PolicyRule] = []
    for item in policy_raw.get("rules", []):
        target_raw = item.get("target")
        if not isinstance(target_raw, dict):
            raise CLIError(f"Policy rule {item!r} is missing a valid 'target' object.")
        rules.append(
            PolicyRule(
                name=str(item["name"]),
                target=PolicyTarget(
                    instance=str(target_raw["instance"]),
                    protocol=str(target_raw.get("protocol", "http")),
                    export_name=target_raw.get("export_name"),
                ),
                apps=[str(x) for x in item.get("apps", [])],
                domains=[str(x) for x in item.get("domains", [])],
                urls=[str(x) for x in item.get("urls", [])],
                notes=item.get("notes"),
            )
        )

    policy = PolicyConfig(
        rules=rules,
        default_target=default_target,
        bypass_domains=[str(x) for x in policy_raw.get("bypass_domains", [])],
    )
    validate_app_config(AppConfig(runtime=runtime, instance_overrides=instance_overrides, policy=policy))
    return AppConfig(runtime=runtime, instance_overrides=instance_overrides, policy=policy)


def validate_app_config(config: AppConfig) -> None:
    if config.runtime.anonymity_level not in ANONYMITY_PROFILES:
        raise CLIError(
            f"Unknown runtime anonymity_level '{config.runtime.anonymity_level}'. "
            f"Use one of: {', '.join(sorted(ANONYMITY_PROFILES))}"
        )
    seen = set()
    for override in config.instance_overrides:
        if override.name in seen:
            raise CLIError(f"Duplicate instance override name: {override.name}")
        seen.add(override.name)
        if override.anonymity_level and override.anonymity_level not in ANONYMITY_PROFILES:
            raise CLIError(f"Unknown instance anonymity_level '{override.anonymity_level}' for {override.name}")
    valid_names = {f"tor{i}" for i in range(1, config.runtime.count + 1)}
    for override in config.instance_overrides:
        if override.name not in valid_names:
            raise CLIError(
                f"Instance override name '{override.name}' is outside configured count={config.runtime.count}. "
                f"Expected one of: {', '.join(sorted(valid_names))}"
            )
    for rule in config.policy.rules:
        if rule.target.instance not in valid_names:
            raise CLIError(f"Policy rule '{rule.name}' targets unknown instance '{rule.target.instance}'.")
        if rule.target.protocol not in {"http", "socks5"}:
            raise CLIError(f"Policy rule '{rule.name}' has unsupported protocol '{rule.target.protocol}'.")
    if config.policy.default_target:
        if config.policy.default_target.instance not in valid_names:
            raise CLIError(
                f"Default policy target uses unknown instance '{config.policy.default_target.instance}'."
            )
        if config.policy.default_target.protocol not in {"http", "socks5"}:
            raise CLIError(
                f"Default policy target has unsupported protocol '{config.policy.default_target.protocol}'."
            )


def build_transport_plugin_line(
    *,
    bridge_lines: list[str],
    requested_transport: str | None,
    paths: BinaryPaths,
    plugin_override: str | None,
) -> str | None:
    if not bridge_lines and not requested_transport:
        return None

    transport = requested_transport
    if not transport and bridge_lines:
        first = bridge_lines[0]
        parts = first.split()
        if first.startswith("Bridge ") and len(parts) >= 2:
            transport = parts[1]
        elif parts:
            transport = parts[0]

    if not transport:
        return None

    transport = transport.strip().lower()

    if transport == "obfs4":
        if plugin := plugin_override or paths.obfs4proxy:
            return f"ClientTransportPlugin obfs4 exec {plugin}"

        else:
            raise CLIError(
                "Detected obfs4 bridges but obfs4proxy is unavailable. Install it with: brew install obfs4proxy"
            )
    raise CLIError(
        f"Unsupported pluggable transport '{transport}'. "
        "This version auto-handles obfs4proxy only."
    )


def merge_runtime(base: RuntimeOptions, override: InstanceOverride) -> RuntimeOptions:
    return RuntimeOptions(
        count=base.count,
        socks_base=base.socks_base,
        control_base=base.control_base,
        privoxy_base=base.privoxy_base,
        use_privoxy=base.use_privoxy if override.use_privoxy is None else override.use_privoxy,
        bridge_file=override.bridge_file or base.bridge_file,
        pluggable_transport=override.pluggable_transport or base.pluggable_transport,
        anonymity_level=override.anonymity_level or base.anonymity_level,
        exit_nodes=override.exit_nodes if override.exit_nodes is not None else base.exit_nodes,
        exclude_nodes=override.exclude_nodes if override.exclude_nodes is not None else base.exclude_nodes,
        strict_nodes=base.strict_nodes if override.strict_nodes is None else override.strict_nodes,
        dns_port_base=base.dns_port_base,
        enable_dnsport=base.enable_dnsport,
        custom_tor_options={**base.custom_tor_options, **override.custom_tor_options},
        transport_plugin_path=base.transport_plugin_path,
    )


def build_instance_config(
    idx: int,
    runtime: RuntimeOptions,
    override: InstanceOverride | None,
    paths: BinaryPaths,
) -> InstanceConfig:
    name = f"tor{idx}"
    effective = merge_runtime(runtime, override) if override else runtime

    bridge_file = Path(effective.bridge_file).expanduser() if effective.bridge_file else None
    bridge_lines = parse_bridge_file(bridge_file) if bridge_file else []
    transport_plugin_line = build_transport_plugin_line(
        bridge_lines=bridge_lines,
        requested_transport=effective.pluggable_transport,
        paths=paths,
        plugin_override=effective.transport_plugin_path,
    )

    tor_dir = INSTANCES_DIR / name
    tor_data_dir = tor_dir / "data"
    privoxy_port = runtime.privoxy_base + (idx - 1) * 2 if effective.use_privoxy else None
    dns_port = runtime.dns_port_base + (idx - 1) * 2 if effective.enable_dnsport and runtime.dns_port_base else None

    return InstanceConfig(
        idx=idx,
        name=name,
        socks_port=runtime.socks_base + (idx - 1) * 2,
        control_port=runtime.control_base + (idx - 1) * 2,
        privoxy_port=privoxy_port,
        dns_port=dns_port,
        tor_dir=str(tor_dir),
        tor_data_dir=str(tor_data_dir),
        torrc_path=str(tor_dir / "torrc"),
        tor_pid_path=str(tor_dir / "tor.pid"),
        tor_log_path=str(tor_dir / "tor.log"),
        privoxy_conf_path=str(tor_dir / "config.privoxy") if effective.use_privoxy else None,
        privoxy_pid_path=str(tor_dir / "privoxy.pid") if effective.use_privoxy else None,
        privoxy_log_path=str(tor_dir / "privoxy.log") if effective.use_privoxy else None,
        bridge_mode=bool(bridge_lines),
        bridge_lines=bridge_lines,
        transport_plugin_line=transport_plugin_line,
        role=override.role if override else None,
        notes=override.notes if override else None,
    )


def build_torrc(cfg: InstanceConfig, runtime: RuntimeOptions, override: InstanceOverride | None) -> str:
    effective = merge_runtime(runtime, override) if override else runtime
    profile = ANONYMITY_PROFILES[effective.anonymity_level]

    lines: list[str] = [
        f"DataDirectory {cfg.tor_data_dir}",
        f"PidFile {cfg.tor_pid_path}",
        f"Log notice file {cfg.tor_log_path}",
        f"SocksPort 127.0.0.1:{cfg.socks_port} {profile['SocksPortFlags']}",
        f"ControlPort 127.0.0.1:{cfg.control_port}",
        "CookieAuthentication 1",
        "CookieAuthFileGroupReadable 0",
        "DataDirectoryGroupReadable 0",
        "ControlPortWriteToFile control_port.txt",
        "ControlPortFileGroupReadable 0",
    ]

    if cfg.dns_port:
        lines.append(f"DNSPort 127.0.0.1:{cfg.dns_port}")

    merged = dict(ADVANCED_TOR_DEFAULTS)
    for k, v in profile.items():
        if k != "SocksPortFlags":
            merged[k] = v
    merged |= effective.custom_tor_options

    if effective.exit_nodes:
        merged["ExitNodes"] = effective.exit_nodes
    if effective.exclude_nodes:
        merged["ExcludeNodes"] = effective.exclude_nodes
    if effective.strict_nodes:
        merged["StrictNodes"] = "1"
    if cfg.bridge_mode:
        merged["UseBridges"] = "1"

    lines.extend(f"{key} {value}" for key, value in merged.items())
    if cfg.transport_plugin_line:
        lines.append(cfg.transport_plugin_line)

    if cfg.bridge_mode:
        for line in cfg.bridge_lines:
            if line.startswith("Bridge "):
                lines.append(line)
            else:
                lines.append(f"Bridge {line}")

    return "\n".join(lines) + "\n"


def build_privoxy_conf(cfg: InstanceConfig) -> str:
    if not cfg.privoxy_port or not cfg.privoxy_conf_path or not cfg.privoxy_log_path or not cfg.privoxy_pid_path:
        raise CLIError(f"{cfg.name}: Privoxy is not enabled for this instance.")

    lines = [
        f"confdir {Path(cfg.privoxy_conf_path).parent}",
        f"logdir {Path(cfg.privoxy_conf_path).parent}",
        f"pidfile {Path(cfg.privoxy_pid_path).name}",
        f"listen-address 127.0.0.1:{cfg.privoxy_port}",
        "toggle 1",
        "enable-remote-toggle 0",
        "enable-edit-actions 0",
        "enforce-blocks 0",
        "buffer-limit 4096",
        f"forward-socks5t / 127.0.0.1:{cfg.socks_port} .",
        "accept-intercepted-requests 0",
        "split-large-forms 0",
        "keep-alive-timeout 5",
        "socket-timeout 60",
        "permit-access 127.0.0.1",
        "permit-access localhost",
        f"logfile {Path(cfg.privoxy_log_path).name}",
    ]
    return "\n".join(lines) + "\n"


def write_instance_files(cfg: InstanceConfig, runtime: RuntimeOptions, override: InstanceOverride | None) -> None:
    ensure_dir(Path(cfg.tor_dir))
    data_dir = Path(cfg.tor_data_dir)
    ensure_dir(data_dir)
    os.chmod(data_dir, 0o700)
    atomic_write_text(Path(cfg.torrc_path), build_torrc(cfg, runtime, override))
    if cfg.privoxy_conf_path:
        atomic_write_text(Path(cfg.privoxy_conf_path), build_privoxy_conf(cfg))


def start_tor(cfg: InstanceConfig, paths: BinaryPaths) -> None:
    subprocess.Popen(
        [paths.tor, "-f", cfg.torrc_path],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    if not wait_for_port("127.0.0.1", cfg.socks_port, timeout=30.0):
        log_tail = tail_file(Path(cfg.tor_log_path), 40)
        raise CLIError(
            f"{cfg.name}: Tor did not open SOCKS port {cfg.socks_port}.\n"
            f"tor log tail:\n{log_tail}"
        )


def start_privoxy(cfg: InstanceConfig, paths: BinaryPaths) -> None:
    if not paths.privoxy:
        raise CLIError("Privoxy binary not found.")
    if not cfg.privoxy_conf_path or not cfg.privoxy_port:
        raise CLIError(f"{cfg.name}: Privoxy not configured for this instance.")

    subprocess.Popen(
        [paths.privoxy, "--no-daemon", cfg.privoxy_conf_path],
        cwd=str(Path(cfg.privoxy_conf_path).parent),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    if not wait_for_port("127.0.0.1", cfg.privoxy_port, timeout=15.0):
        log_tail = tail_file(Path(cfg.privoxy_log_path or ""), 40)
        raise CLIError(
            f"{cfg.name}: Privoxy did not open port {cfg.privoxy_port}.\n"
            f"privoxy log tail:\n{log_tail}"
        )


def stop_instance(cfg: InstanceConfig) -> None:
    privoxy_pid = read_pid(Path(cfg.privoxy_pid_path)) if cfg.privoxy_pid_path else None
    tor_pid = read_pid(Path(cfg.tor_pid_path))
    if privoxy_pid:
        terminate_pid(privoxy_pid)
    if tor_pid:
        terminate_pid(tor_pid)


def read_cookie_hex(cfg: InstanceConfig) -> str:
    cookie_path = Path(cfg.tor_data_dir) / "control_auth_cookie"
    if not cookie_path.exists():
        raise CLIError(f"{cfg.name}: control auth cookie missing: {cookie_path}")
    return cookie_path.read_bytes().hex().upper()


def control_command(cfg: InstanceConfig, commands: list[str], timeout: float = 5.0) -> list[str]:
    cookie = read_cookie_hex(cfg)
    responses: list[str] = []
    with socket.create_connection(("127.0.0.1", cfg.control_port), timeout=timeout) as sock:
        sock.sendall(f"AUTHENTICATE {cookie}\r\n".encode("ascii"))
        auth = sock.recv(4096).decode("utf-8", errors="replace").strip()
        responses.append(auth)
        if not auth.startswith("250"):
            raise CLIError(f"{cfg.name}: AUTHENTICATE failed: {auth}")
        for command in commands:
            sock.sendall((command + "\r\n").encode("ascii"))
            time.sleep(0.05)
            chunk = sock.recv(65536).decode("utf-8", errors="replace").strip()
            responses.append(chunk)
        sock.sendall(b"QUIT\r\n")
    return responses


def send_newnym(cfg: InstanceConfig) -> None:
    responses = control_command(cfg, ["SIGNAL NEWNYM"])
    if len(responses) < 2 or not responses[1].startswith("250"):
        raise CLIError(f"{cfg.name}: NEWNYM failed: {responses[-1] if responses else 'unknown error'}")


def get_bw_cache(cfg: InstanceConfig) -> list[tuple[int, int]]:
    responses = control_command(cfg, ["GETINFO bw-event-cache"])
    for resp in responses:
        if "bw-event-cache=" in resp:
            data = resp.split("bw-event-cache=", 1)[1]
            data = data.replace("250+", "").replace("250-", "").strip()
            items = []
            for pair in data.split():
                if "," not in pair:
                    continue
                left, right = pair.split(",", 1)
                try:
                    items.append((int(left), int(right)))
                except ValueError:
                    continue
            return items
    return []


def tail_file(path: Path, max_lines: int = 50) -> str:
    if not path.exists():
        return "(no log file)"
    lines = path.read_text(errors="replace").splitlines()
    return "\n".join(lines[-max_lines:]) if lines else "(empty log)"


def _stream_emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def _log_sources_for_target(cfg: InstanceConfig) -> list[tuple[str, Path]]:
    sources: list[tuple[str, Path]] = [("tor", Path(cfg.tor_log_path))]
    if cfg.privoxy_log_path:
        sources.append(("privoxy", Path(cfg.privoxy_log_path)))
    return sources


def _emit_log_line(instance: str, source: str, path: Path, line: str, *, snapshot: bool = False) -> None:
    _stream_emit(
        {
            "event": "log_line",
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "instance": instance,
            "source": source,
            "path": str(path),
            "line": line,
            "snapshot": snapshot,
        }
    )


def _stream_logs_json(targets: list[InstanceConfig], lines: int, interval: float) -> int:
    offsets: dict[str, int] = {}
    pending: dict[str, str] = {}

    _stream_emit(
        {
            "event": "stream_started",
            "stream": "logs",
            "instance": targets[0].name if len(targets) == 1 else None,
        }
    )

    watched: list[tuple[InstanceConfig, str, Path]] = []
    for cfg in targets:
        for source, log_path in _log_sources_for_target(cfg):
            watched.append((cfg, source, log_path))
            if log_path.exists():
                for line in tail_file(log_path, lines).splitlines():
                    if line and not line.startswith("("):
                        _emit_log_line(cfg.name, source, log_path, line, snapshot=True)
                with contextlib.suppress(OSError):
                    offsets[str(log_path)] = log_path.stat().st_size
            pending[str(log_path)] = ""

    try:
        while True:
            for cfg, source, log_path in watched:
                key = str(log_path)
                if not log_path.exists():
                    continue

                with contextlib.suppress(OSError):
                    size = log_path.stat().st_size
                    if size < offsets.get(key, 0):
                        offsets[key] = 0
                        pending[key] = ""

                with contextlib.suppress(OSError):
                    with log_path.open("r", encoding="utf-8", errors="replace") as handle:
                        handle.seek(offsets.get(key, 0))
                        chunk = handle.read()
                        offsets[key] = handle.tell()

                    if not chunk:
                        continue

                    text = pending.get(key, "") + chunk
                    if text.endswith("\n"):
                        pending[key] = ""
                        ready = text
                    elif "\n" in text:
                        ready, pending[key] = text.rsplit("\n", 1)
                    else:
                        pending[key] = text
                        ready = ""

                    for line in ready.splitlines():
                        if line:
                            _emit_log_line(cfg.name, source, log_path, line)

            time.sleep(interval)
    except KeyboardInterrupt:
        return 0


def _build_traffic_rows(targets: list[InstanceConfig], history: dict[str, deque[int]], width: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for cfg in targets:
        pairs = get_bw_cache(cfg)
        latest = pairs[-1] if pairs else (0, 0)
        total = latest[0] + latest[1]
        history[cfg.name].append(total)
        rows.append(
            {
                "instance": cfg.name,
                "readBytesPerSec": latest[0],
                "writeBytesPerSec": latest[1],
                "totalBytesPerSec": total,
                "readHuman": pretty_bytes(latest[0]),
                "writeHuman": pretty_bytes(latest[1]),
                "totalHuman": pretty_bytes(total),
                "sparkline": render_sparkline(list(history[cfg.name]), width=width),
            }
        )
    return rows


def _stream_traffic_json(targets: list[InstanceConfig], interval: float, width: int) -> int:
    history: dict[str, deque[int]] = {cfg.name: deque(maxlen=width) for cfg in targets}
    _stream_emit(
        {
            "event": "stream_started",
            "stream": "traffic",
            "instance": targets[0].name if len(targets) == 1 else None,
        }
    )

    try:
        while True:
            _stream_emit(
                {
                    "event": "traffic_snapshot",
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "rows": _build_traffic_rows(targets, history, width),
                }
            )
            time.sleep(interval)
    except KeyboardInterrupt:
        return 0


def build_launch_agent_label(instance_name: str, service: str) -> str:
    return f"com.user.{APP_NAME}.{instance_name}.{service}"


def build_launch_agent_path(instance_name: str, service: str) -> Path:
    return LAUNCH_AGENTS_DIR / f"{build_launch_agent_label(instance_name, service)}.plist"


def build_launch_plist(
    *,
    label: str,
    program_arguments: list[str],
    working_directory: str,
    stdout_path: str,
    stderr_path: str,
    keep_alive: bool = True,
) -> bytes:
    payload = {
        "Label": label,
        "ProgramArguments": program_arguments,
        "RunAtLoad": True,
        "KeepAlive": keep_alive,
        "WorkingDirectory": working_directory,
        "StandardOutPath": stdout_path,
        "StandardErrorPath": stderr_path,
        "ProcessType": "Background",
    }
    return plistlib.dumps(payload)


def install_launch_agents_for_instance(cfg: InstanceConfig, paths: BinaryPaths) -> list[Path]:
    ensure_dir(LAUNCH_AGENTS_DIR)
    created: list[Path] = []

    tor_label = build_launch_agent_label(cfg.name, "tor")
    tor_plist = build_launch_agent_path(cfg.name, "tor")
    tor_stdout = str(Path(cfg.tor_dir) / "launchd.tor.stdout.log")
    tor_stderr = str(Path(cfg.tor_dir) / "launchd.tor.stderr.log")
    tor_plist.write_bytes(
        build_launch_plist(
            label=tor_label,
            program_arguments=[paths.tor, "-f", cfg.torrc_path],
            working_directory=cfg.tor_dir,
            stdout_path=tor_stdout,
            stderr_path=tor_stderr,
            keep_alive=True,
        )
    )
    created.append(tor_plist)

    if cfg.privoxy_conf_path and paths.privoxy:
        px_label = build_launch_agent_label(cfg.name, "privoxy")
        px_plist = build_launch_agent_path(cfg.name, "privoxy")
        px_stdout = str(Path(cfg.tor_dir) / "launchd.privoxy.stdout.log")
        px_stderr = str(Path(cfg.tor_dir) / "launchd.privoxy.stderr.log")
        px_plist.write_bytes(
            build_launch_plist(
                label=px_label,
                program_arguments=[paths.privoxy, "--no-daemon", cfg.privoxy_conf_path],
                working_directory=cfg.tor_dir,
                stdout_path=px_stdout,
                stderr_path=px_stderr,
                keep_alive=True,
            )
        )
        created.append(px_plist)

    return created


def launchctl_bootstrap(plist_path: Path) -> tuple[bool, str]:
    domain = f"gui/{os.getuid()}"
    proc = maybe_run(["launchctl", "bootstrap", domain, str(plist_path)])
    if proc and proc.returncode == 0:
        return True, "bootstrap ok"
    _ = maybe_run(["launchctl", "bootout", domain, str(plist_path)])
    proc2 = maybe_run(["launchctl", "bootstrap", domain, str(plist_path)])
    if proc2 and proc2.returncode == 0:
        return True, "reloaded"
    detail = (proc2.stderr or proc2.stdout or "").strip() if proc2 else ""
    return False, detail or "launchctl bootstrap failed"


def launchctl_bootout(plist_path: Path) -> tuple[bool, str]:
    domain = f"gui/{os.getuid()}"
    proc = maybe_run(["launchctl", "bootout", domain, str(plist_path)])
    if proc and proc.returncode == 0:
        return True, "bootout ok"
    detail = (proc.stderr or proc.stdout or "").strip() if proc else ""
    return False, detail or "launchctl bootout failed"


def verify_one_instance(cfg: InstanceConfig, *, timeout: float = 20.0) -> dict[str, Any]:
    if not cfg.privoxy_port:
        raise CLIError(f"{cfg.name}: Privoxy is required for built-in verify.")
    proxy_url = f"http://127.0.0.1:{cfg.privoxy_port}"
    handler = urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
    opener = urllib.request.build_opener(handler)
    opener.addheaders = [("User-Agent", "multitor-macos-verify/2.0")]

    result: dict[str, Any] = {
        "instance": cfg.name,
        "ok": False,
        "via": "privoxy",
        "port": cfg.privoxy_port,
        "tor_check": None,
        "ip_text": None,
        "errors": [],
    }

    for url in VERIFY_URLS:
        try:
            with opener.open(url, timeout=timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace").strip()
            if "check.torproject.org/api/ip" in url:
                result["tor_check"] = json.loads(body)
            else:
                result["ip_text"] = body
        except Exception as exc:
            result["errors"].append(f"{cfg.name}: verify fetch failed for {url}: {exc}")

    tor_check = result.get("tor_check") or {}
    if isinstance(tor_check, dict) and tor_check.get("IsTor") is True:
        result["ok"] = True
    return result


def render_sparkline(values: list[int], width: int = 32) -> str:
    bars = "▁▂▃▄▅▆▇█"
    if not values:
        return ""
    if len(values) > width:
        values = values[-width:]
    vmax = max(values) or 1
    out = [bars[round((value / vmax) * (len(bars) - 1))] for value in values]
    return "".join(out)


def pretty_bytes(num: int) -> str:
    value = float(num)
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if value < 1024.0 or unit == "TB":
            return f"{value:.1f}{unit}"
        value /= 1024.0
    return f"{value:.1f}TB"


def list_configs_from_state() -> tuple[RuntimeOptions, list[InstanceConfig], PolicyConfig, BinaryPaths]:
    state = load_state()
    if not state:
        return (
            RuntimeOptions(
                count=0,
                socks_base=0,
                control_base=0,
                privoxy_base=0,
                use_privoxy=False,
                bridge_file=None,
                pluggable_transport=None,
                anonymity_level="balanced",
                exit_nodes=None,
                exclude_nodes=None,
                strict_nodes=False,
                dns_port_base=None,
                enable_dnsport=False,
                custom_tor_options={},
                transport_plugin_path=None,
            ),
            [],
            PolicyConfig(),
            detect_binaries(),
        )

    runtime = RuntimeOptions(**state["runtime_options"])
    configs = [InstanceConfig(**item) for item in state["instances"]]

    policy_raw = state.get("policy", {})
    default_target = None
    if policy_raw.get("default_target"):
        default_target = PolicyTarget(**policy_raw["default_target"])
    policy = PolicyConfig(
        rules=[
            PolicyRule(name=item["name"], target=PolicyTarget(**item["target"]), apps=item.get("apps", []), domains=item.get("domains", []), urls=item.get("urls", []), notes=item.get("notes"))
            for item in policy_raw.get("rules", [])
        ],
        default_target=default_target,
        bypass_domains=policy_raw.get("bypass_domains", []),
    )
    return runtime, configs, policy, detect_binaries()


def get_instance_by_name(configs: list[InstanceConfig], name: str) -> InstanceConfig:
    wanted = name if name.startswith("tor") else f"tor{name}"
    if target := next((cfg for cfg in configs if cfg.name == wanted), None):
        return target
    else:
        raise CLIError(f"Unknown instance: {name}")


def match_domain_pattern(hostname: str, pattern: str) -> bool:
    host = hostname.lower()
    pat = pattern.lower()
    if pat.startswith("."):
        return host.endswith(pat)
    return host == pat or host.endswith(f".{pat}")


def resolve_policy(
    policy: PolicyConfig,
    *,
    app_name: str | None = None,
    hostname: str | None = None,
    url: str | None = None,
) -> tuple[PolicyTarget | None, str]:
    if url and not hostname:
        parsed = urllib.parse.urlparse(url)
        hostname = parsed.hostname

    if hostname:
        for bypass in policy.bypass_domains:
            if match_domain_pattern(hostname, bypass):
                return None, f"bypass:{bypass}"

    for rule in policy.rules:
        if app_name and any(app_name.lower() == x.lower() for x in rule.apps):
            return rule.target, f"rule:{rule.name}:app"
        if hostname:
            for domain in rule.domains:
                if match_domain_pattern(hostname, domain):
                    return rule.target, f"rule:{rule.name}:domain"
        if url:
            for prefix in rule.urls:
                if url.startswith(prefix):
                    return rule.target, f"rule:{rule.name}:url"

    if policy.default_target:
        return policy.default_target, "default"
    return None, "no-match"


def build_proxy_env(cfg: InstanceConfig, protocol: str) -> dict[str, str]:
    if protocol == "http":
        if not cfg.privoxy_port:
            raise CLIError(f"{cfg.name}: HTTP policy requested but Privoxy is not enabled.")
        proxy = f"http://127.0.0.1:{cfg.privoxy_port}"
        return {
            "HTTP_PROXY": proxy,
            "HTTPS_PROXY": proxy,
            "http_proxy": proxy,
            "https_proxy": proxy,
        }
    if protocol == "socks5":
        proxy = f"socks5h://127.0.0.1:{cfg.socks_port}"
        return {
            "ALL_PROXY": proxy,
            "all_proxy": proxy,
        }
    raise CLIError(f"Unsupported protocol: {protocol}")


def build_pac(policy: PolicyConfig, configs: list[InstanceConfig]) -> str:
    lookup = {cfg.name: cfg for cfg in configs}
    lines = [
        "function FindProxyForURL(url, host) {",
    ]
    for bypass in policy.bypass_domains:
        if bypass.startswith("."):
            suffix = json.dumps("." + bypass[1:])
            lines.append(f"  if (dnsDomainIs(host, {suffix})) return \"DIRECT\";")
        else:
            lines.append(f"  if (host === {json.dumps(bypass)}) return \"DIRECT\";")

    for rule in policy.rules:
        target = lookup.get(rule.target.instance)
        if not target:
            continue
        if rule.target.protocol == "http":
            if not target.privoxy_port:
                continue
            action = json.dumps(f"PROXY 127.0.0.1:{target.privoxy_port}")
        else:
            action = json.dumps(f"SOCKS5 127.0.0.1:{target.socks_port}")
        for domain in rule.domains:
            if domain.startswith("."):
                lines.append(f"  if (dnsDomainIs(host, {json.dumps(domain)})) return {action};")
            else:
                lines.append(f"  if (host === {json.dumps(domain)}) return {action};")
        lines.extend(
            f"  if (shExpMatch(url, {json.dumps(prefix + '*')})) return {action};"
            for prefix in rule.urls
        )
    if policy.default_target:
        if target := lookup.get(policy.default_target.instance):
            if policy.default_target.protocol == "http" and target.privoxy_port:
                default_action = f'PROXY 127.0.0.1:{target.privoxy_port}'
            else:
                default_action = f'SOCKS5 127.0.0.1:{target.socks_port}'
            lines.append(f'  return "{default_action}";')
        else:
            lines.append('  return "DIRECT";')
    else:
        lines.append('  return "DIRECT";')

    lines.append("}")
    return "\n".join(lines) + "\n"


def cmd_config_example(args: argparse.Namespace) -> int:
    out = Path(args.output).expanduser() if args.output else None
    payload = json.dumps(EXAMPLE_CONFIG, indent=2) + "\n"
    if out:
        atomic_write_text(out, payload)
        print(f"Wrote example config to {out}")
    else:
        print(payload, end="")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    paths = detect_binaries()

    if args.config:
        app_config = load_config_file(Path(args.config).expanduser())
        require_privoxy = app_config.runtime.use_privoxy
        require_obfs4 = False
        for override in app_config.instance_overrides:
            effective = merge_runtime(app_config.runtime, override)
            bridge_lines = parse_bridge_file(Path(effective.bridge_file).expanduser()) if effective.bridge_file else []
            transport_line = build_transport_plugin_line(
                bridge_lines=bridge_lines,
                requested_transport=effective.pluggable_transport,
                paths=paths,
                plugin_override=effective.transport_plugin_path,
            )
            if transport_line and "obfs4" in transport_line:
                require_obfs4 = True
    else:
        bridge_lines = parse_bridge_file(Path(args.bridge_file).expanduser()) if args.bridge_file else []
        transport_line = build_transport_plugin_line(
            bridge_lines=bridge_lines,
            requested_transport=args.pluggable_transport,
            paths=paths,
            plugin_override=args.transport_plugin_path,
        )
        require_privoxy = args.use_privoxy
        require_obfs4 = bool(transport_line and "obfs4" in transport_line)

    issues = validate_environment(paths, require_privoxy=require_privoxy, require_obfs4=require_obfs4)
    result = {
        "binaries": asdict(paths),
        "issues": issues,
    }
    print(json.dumps(result, indent=2))
    return 1 if issues else 0


def cmd_init(args: argparse.Namespace) -> int:
    paths = detect_binaries()

    if args.config:
        app_config = load_config_file(Path(args.config).expanduser())
        runtime = app_config.runtime
        overrides = {item.name: item for item in app_config.instance_overrides}
        policy = app_config.policy
    else:
        runtime = RuntimeOptions(
            count=args.count,
            socks_base=args.socks_base,
            control_base=args.control_base,
            privoxy_base=args.privoxy_base,
            use_privoxy=not args.no_privoxy,
            bridge_file=str(Path(args.bridge_file).expanduser()) if args.bridge_file else None,
            pluggable_transport=args.pluggable_transport,
            anonymity_level=args.anonymity_level,
            exit_nodes=args.exit_nodes,
            exclude_nodes=args.exclude_nodes,
            strict_nodes=args.strict_nodes,
            dns_port_base=args.dns_port_base,
            enable_dnsport=args.enable_dnsport,
            custom_tor_options=parse_tor_overrides(args.tor_opt),
            transport_plugin_path=args.transport_plugin_path,
        )
        overrides = {}
        policy = PolicyConfig()

    require_clean_port_range(runtime.socks_base, runtime.control_base, runtime.privoxy_base)
    if runtime.enable_dnsport and runtime.dns_port_base is not None:
        require_clean_port_range(runtime.dns_port_base)

    configs = [
        build_instance_config(idx=i, runtime=runtime, override=overrides.get(f"tor{i}"), paths=paths)
        for i in range(1, runtime.count + 1)
    ]

    require_privoxy = any(cfg.privoxy_port is not None for cfg in configs)
    require_obfs4 = any(cfg.transport_plugin_line and "obfs4" in cfg.transport_plugin_line for cfg in configs)
    if issues := validate_environment(
        paths, require_privoxy=require_privoxy, require_obfs4=require_obfs4
    ):
        raise CLIError("\n".join(issues))

    if args.force:
        state = load_state()
        if state:
            for item in state.get("instances", []):
                stop_instance(InstanceConfig(**item))

    setup_instances(configs, runtime, overrides)


    start_instances(configs, paths)


    state = {
        "created_at_epoch": int(time.time()),
        "runtime_options": asdict(runtime),
        "instances": [asdict(cfg) for cfg in configs],
        "policy": {
            "default_target": asdict(policy.default_target) if policy.default_target else None,
            "bypass_domains": policy.bypass_domains,
            "rules": [
                {
                    "name": item.name,
                    "target": asdict(item.target),
                    "apps": item.apps,
                    "domains": item.domains,
                    "urls": item.urls,
                    "notes": item.notes,
                }
                for item in policy.rules
            ],
        },
        "config_path": str(Path(args.config).expanduser()) if args.config else None,
        "binaries": asdict(paths),
    }
    save_state(state)

    print("\nStarted instances:")
    for cfg in configs:
        parts = [f"{cfg.name}: socks5://127.0.0.1:{cfg.socks_port}"]
        if cfg.privoxy_port:
            parts.append(f"http://127.0.0.1:{cfg.privoxy_port}")
        if cfg.role:
            parts.append(f"role={cfg.role}")
        print("  " + "  ".join(parts))

    return 0


def print_instance_status(cfg: InstanceConfig) -> None:
    """
    Print status block for single instance.
    """
    tor_ok = bool(read_pid(Path(cfg.tor_pid_path))) and is_port_open("127.0.0.1", cfg.socks_port)
    px_ok = bool(cfg.privoxy_pid_path and read_pid(Path(cfg.privoxy_pid_path))) and bool(
        cfg.privoxy_port and is_port_open("127.0.0.1", cfg.privoxy_port)
    )
    print(cfg.name)
    print(f"  TOR      : {'UP' if tor_ok else 'DOWN'}")
    print(f"  SOCKS    : 127.0.0.1:{cfg.socks_port}")
    print(f"  CONTROL  : 127.0.0.1:{cfg.control_port}")
    if cfg.privoxy_port:
        print(f"  PRIVOXY  : {'UP' if px_ok else 'DOWN'}")
        print(f"  HTTP     : 127.0.0.1:{cfg.privoxy_port}")
    if cfg.role:
        print(f"  ROLE     : {cfg.role}")
    if cfg.notes:
        print(f"  NOTES    : {cfg.notes}")
    print()


def print_policy_summary(policy: PolicyConfig) -> None:
    """
    Print policy rules and default target.
    """
    if policy.rules or policy.default_target:
        print("Policies:")
        for rule in policy.rules:
            print(
                f"  {rule.name}: {rule.target.instance}/{rule.target.protocol} "
                f"apps={rule.apps or '-'} domains={rule.domains or '-'} urls={rule.urls or '-'}"
            )
        if policy.default_target:
            print(
                f"  default: {policy.default_target.instance}/{policy.default_target.protocol}"
            )
        print()


def _policy_payload(policy: PolicyConfig) -> dict[str, Any]:
    return {
        "defaultTarget": asdict(policy.default_target) if policy.default_target else None,
        "bypassDomains": policy.bypass_domains,
        "rules": [
            {
                "name": rule.name,
                "target": asdict(rule.target),
                "apps": rule.apps,
                "domains": rule.domains,
                "urls": rule.urls,
                "notes": rule.notes,
            }
            for rule in policy.rules
        ],
    }


def _instance_status_payload(cfg: InstanceConfig) -> dict[str, Any]:
    tor_pid = read_pid(Path(cfg.tor_pid_path))
    tor_up = bool(tor_pid) and is_port_open("127.0.0.1", cfg.socks_port)
    privoxy_pid = read_pid(Path(cfg.privoxy_pid_path)) if cfg.privoxy_pid_path else None
    privoxy_enabled = cfg.privoxy_port is not None
    privoxy_up = bool(privoxy_pid) and bool(
        cfg.privoxy_port and is_port_open("127.0.0.1", cfg.privoxy_port)
    )

    return {
        "name": cfg.name,
        "role": cfg.role,
        "notes": cfg.notes,
        "tor": {
            "up": tor_up,
            "pid": tor_pid,
            "socksPort": cfg.socks_port,
            "controlPort": cfg.control_port,
            "logPath": cfg.tor_log_path,
            "dataDir": cfg.tor_data_dir,
        },
        "privoxy": {
            "enabled": privoxy_enabled,
            "up": privoxy_up,
            "pid": privoxy_pid,
            "httpPort": cfg.privoxy_port,
            "logPath": cfg.privoxy_log_path,
        },
        "dns": {
            "enabled": cfg.dns_port is not None,
            "port": cfg.dns_port,
        },
    }


def _status_payload(configs: list[InstanceConfig], policy: PolicyConfig) -> dict[str, Any]:
    instances = [_instance_status_payload(cfg) for cfg in configs]
    tor_up_count = sum(1 for item in instances if item["tor"]["up"])
    privoxy_enabled_count = sum(1 for item in instances if item["privoxy"]["enabled"])
    privoxy_up_count = sum(1 for item in instances if item["privoxy"]["up"])
    return {
        "event": "status_snapshot",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "baseDir": str(APP_SUPPORT),
        "summary": {
            "instanceCount": len(instances),
            "torUpCount": tor_up_count,
            "torDownCount": len(instances) - tor_up_count,
            "privoxyEnabledCount": privoxy_enabled_count,
            "privoxyUpCount": privoxy_up_count,
            "healthy": tor_up_count == len(instances) and privoxy_up_count == privoxy_enabled_count,
        },
        "instances": instances,
        "policy": _policy_payload(policy),
    }


def _verify_payload(results: list[dict[str, Any]]) -> dict[str, Any]:
    ok_count = sum(1 for item in results if item.get("ok"))
    return {
        "event": "verify_results",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "summary": {
            "checkedCount": len(results),
            "okCount": ok_count,
            "failedCount": len(results) - ok_count,
            "healthy": ok_count == len(results),
        },
        "instances": results,
    }


def _empty_status_payload(policy: PolicyConfig, *, message: str = "No saved state.") -> dict[str, Any]:
    return {
        "event": "status_snapshot",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "baseDir": str(APP_SUPPORT),
        "summary": {
            "instanceCount": 0,
            "torUpCount": 0,
            "torDownCount": 0,
            "privoxyEnabledCount": 0,
            "privoxyUpCount": 0,
            "healthy": False,
        },
        "instances": [],
        "policy": _policy_payload(policy),
        "message": message,
    }


def _stream_status_json(configs: list[InstanceConfig], policy: PolicyConfig, interval: float) -> int:
    _stream_emit(
        {
            "event": "stream_started",
            "stream": "status",
            "instance": configs[0].name if len(configs) == 1 else None,
        }
    )

    try:
        while True:
            _stream_emit(_status_payload(configs, policy) if configs else _empty_status_payload(policy))
            time.sleep(interval)
    except KeyboardInterrupt:
        return 0


def cmd_status(args: argparse.Namespace) -> int:
    _runtime, configs, policy, _paths = list_configs_from_state()
    if configs and getattr(args, "instance", None):
        configs = [get_instance_by_name(configs, args.instance)]
    if not configs:
        if getattr(args, "json_stream", False):
            return _stream_status_json(configs, policy, args.interval)
        if getattr(args, "json", False):
            print(json.dumps(_empty_status_payload(policy)))
        else:
            print("No saved state.")
        return 0

    if getattr(args, "json_stream", False):
        return _stream_status_json(configs, policy, args.interval)

    if getattr(args, "json", False):
        print(json.dumps(_status_payload(configs, policy)))
        return 0

    print(f"Base dir: {APP_SUPPORT}\n")
    for cfg in configs:
        print_instance_status(cfg)
    print_policy_summary(policy)
    return 0


def cmd_new_id(args: argparse.Namespace) -> int:
    _runtime, configs, _policy, _paths = list_configs_from_state()
    if not configs:
        raise CLIError("No saved state. Run init first.")
    targets = [get_instance_by_name(configs, args.instance)] if args.instance else configs
    for cfg in targets:
        print(f"[~] NEWNYM -> {cfg.name}")
        send_newnym(cfg)
    print("[+] Done.")
    return 0



def cmd_kill(_: argparse.Namespace) -> int:
    state = load_state()
    if not state:
        print("No saved state. Nothing to stop.")
        return 0
    for item in state.get("instances", []):
        cfg = InstanceConfig(**item)
        print(f"[-] Stopping {cfg.name}")
        stop_instance(cfg)
    print("[+] Done.")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    _runtime, configs, _policy, _paths = list_configs_from_state()
    if not configs:
        raise CLIError("No saved state. Run init first.")
    targets = [get_instance_by_name(configs, args.instance)] if args.instance else configs
    results: list[dict[str, Any]] = []
    failures = 0
    for cfg in targets:
        result = verify_one_instance(cfg)
        results.append(result)
        if not result["ok"]:
            failures += 1

    if getattr(args, "json", False):
        print(json.dumps(_verify_payload(results)))
    else:
        for result in results:
            print(json.dumps(result, indent=2))
    return 1 if failures else 0


def cmd_install_launchd(_: argparse.Namespace) -> int:
    _runtime, configs, _policy, paths = list_configs_from_state()
    if not configs:
        raise CLIError("No saved state. Run init first.")
    created_all: list[Path] = []
    for cfg in configs:
        created_all.extend(install_launch_agents_for_instance(cfg, paths))
    for plist in created_all:
        ok, detail = launchctl_bootstrap(plist)
        status = "OK" if ok else "FAIL"
        print(f"[{status}] {plist.name}: {detail}")
    print("\nInstalled launchd LaunchAgents in ~/Library/LaunchAgents")
    return 0


def cmd_uninstall_launchd(_: argparse.Namespace) -> int:
    _runtime, configs, _policy, _paths = list_configs_from_state()
    if not configs:
        raise CLIError("No saved state. Run init first.")
    for cfg in configs:
        for service in ["tor", "privoxy"]:
            plist = build_launch_agent_path(cfg.name, service)
            if plist.exists():
                ok, detail = launchctl_bootout(plist)
                status = "OK" if ok else "WARN"
                print(f"[{status}] {plist.name}: {detail}")
                plist.unlink(missing_ok=True)
    print("\nRemoved launchd LaunchAgents.")
    return 0


def cmd_logs(args: argparse.Namespace) -> int:
    _runtime, configs, _policy, _paths = list_configs_from_state()
    if not configs:
        raise CLIError("No saved state. Run init first.")
    targets = [get_instance_by_name(configs, args.instance)] if args.instance else configs

    if args.json_stream:
        return _stream_logs_json(targets, args.lines, args.interval)

    for index, target in enumerate(targets):
        if index > 0:
            print()
        print(f"## {target.name}")
        print("== Tor log ==")
        print(tail_file(Path(target.tor_log_path), args.lines))
        if target.privoxy_log_path:
            print("\n== Privoxy log ==")
            print(tail_file(Path(target.privoxy_log_path), args.lines))
    return 0


def cmd_traffic(args: argparse.Namespace) -> int:
    _runtime, configs, _policy, _paths = list_configs_from_state()
    if not configs:
        raise CLIError("No saved state. Run init first.")
    targets = [get_instance_by_name(configs, args.instance)] if args.instance else configs

    if args.json_stream:
        return _stream_traffic_json(targets, args.interval, args.width)

    history: dict[str, deque[int]] = {cfg.name: deque(maxlen=args.width) for cfg in targets}
    print("Press Ctrl-C to stop.\n")
    try:
        while True:
            print("\x1b[2J\x1b[H", end="")
            print(f"Traffic view ({time.strftime('%Y-%m-%d %H:%M:%S')})\n")
            for cfg in targets:
                pairs = get_bw_cache(cfg)
                latest = pairs[-1] if pairs else (0, 0)
                total = latest[0] + latest[1]
                history[cfg.name].append(total)
                spark = render_sparkline(list(history[cfg.name]), width=args.width)
                print(
                    f"{cfg.name:<6} "
                    f"R={pretty_bytes(latest[0])}/s "
                    f"W={pretty_bytes(latest[1])}/s "
                    f"T={pretty_bytes(total)}/s  {spark}"
                )
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nStopped.")
        return 0


def cmd_open_nyx(args: argparse.Namespace) -> int:
    _runtime, configs, _policy, paths = list_configs_from_state()
    if not configs:
        raise CLIError("No saved state. Run init first.")
    if not paths.nyx:
        raise CLIError("nyx not found. Install it with: brew install nyx")
    target = get_instance_by_name(configs, args.instance)
    cookie_path = str(Path(target.tor_data_dir) / "control_auth_cookie")
    os.execv(
        paths.nyx,
        [paths.nyx, "-i", "127.0.0.1", "-p", str(target.control_port), "--socket", "", "--cookie", cookie_path],
    )


def cmd_policy_list(_: argparse.Namespace) -> int:
    _runtime, configs, policy, _paths = list_configs_from_state()
    if not configs:
        raise CLIError("No saved state. Run init first.")
    payload = {
        "default_target": asdict(policy.default_target) if policy.default_target else None,
        "bypass_domains": policy.bypass_domains,
        "rules": [
            {
                "name": rule.name,
                "target": asdict(rule.target),
                "apps": rule.apps,
                "domains": rule.domains,
                "urls": rule.urls,
                "notes": rule.notes,
            }
            for rule in policy.rules
        ],
    }
    print(json.dumps(payload, indent=2))
    return 0


def cmd_policy_resolve(args: argparse.Namespace) -> int:
    _runtime, configs, policy, _paths = list_configs_from_state()
    if not configs:
        raise CLIError("No saved state. Run init first.")
    target, reason = resolve_policy(policy, app_name=args.app, hostname=args.host, url=args.url)
    payload: dict[str, Any] = {
        "reason": reason,
        "target": asdict(target) if target else None,
    }
    if target:
        cfg = get_instance_by_name(configs, target.instance)
        payload["endpoints"] = {
            "socks5": f"socks5h://127.0.0.1:{cfg.socks_port}",
            "http": f"http://127.0.0.1:{cfg.privoxy_port}" if cfg.privoxy_port else None,
        }
    print(json.dumps(payload, indent=2))
    return 0


def cmd_policy_env(args: argparse.Namespace) -> int:
    _runtime, configs, policy, _paths = list_configs_from_state()
    if not configs:
        raise CLIError("No saved state. Run init first.")
    target, reason = resolve_policy(policy, app_name=args.app, hostname=args.host, url=args.url)
    if not target:
        print("# DIRECT")
        return 0
    cfg = get_instance_by_name(configs, target.instance)
    env_map = build_proxy_env(cfg, target.protocol)
    if args.format == "json":
        print(json.dumps({"reason": reason, "env": env_map}, indent=2))
        return 0
    for key, value in env_map.items():
        print(f"export {key}={json.dumps(value)}")
    return 0


def cmd_policy_pac(args: argparse.Namespace) -> int:
    _runtime, configs, policy, _paths = list_configs_from_state()
    if not configs:
        raise CLIError("No saved state. Run init first.")
    pac = build_pac(policy, configs)
    out = Path(args.output).expanduser() if args.output else None
    if out:
        atomic_write_text(out, pac)
        print(f"Wrote PAC file to {out}")
    else:
        print(pac, end="")
    return 0


def finalize_init(configs: list[InstanceConfig], runtime: RuntimeOptions, policy: PolicyConfig, paths: BinaryPaths, config_path: str | None) -> None:
    """
    Save state and print final status summary.
    """
    state = {
        "created_at_epoch": int(time.time()),
        "runtime_options": asdict(runtime),
        "instances": [asdict(cfg) for cfg in configs],
        "policy": {
            "default_target": asdict(policy.default_target) if policy.default_target else None,
            "bypass_domains": policy.bypass_domains,
            "rules": [
                {
                    "name": item.name,
                    "target": asdict(item.target),
                    "apps": item.apps,
                    "domains": item.domains,
                    "urls": item.urls,
                    "notes": item.notes,
                }
                for item in policy.rules
            ],
        },
        "config_path": str(Path(config_path).expanduser()) if config_path else None,
        "binaries": asdict(paths),
    }
    save_state(state)

    print("\nStarted instances:")
    for cfg in configs:
        parts = [f"{cfg.name}: socks5://127.0.0.1:{cfg.socks_port}"]
        if cfg.privoxy_port:
            parts.append(f"http://127.0.0.1:{cfg.privoxy_port}")
        if cfg.role:
            parts.append(f"role={cfg.role}")
        print("  " + "  ".join(parts))


def start_instances(configs: list[InstanceConfig], paths: BinaryPaths) -> None:
    """
    Start Tor and Privoxy processes for all configs with status messages.
    """
    for cfg in configs:
        print(f"[+] Starting {cfg.name} (SOCKS {cfg.socks_port}, CTRL {cfg.control_port})")
        start_tor(cfg, paths)
        if cfg.privoxy_port:
            print(f"[+] Starting {cfg.name} Privoxy (HTTP {cfg.privoxy_port})")
            start_privoxy(cfg, paths)



def setup_instances(configs: list[InstanceConfig], runtime: RuntimeOptions, overrides: dict[str, InstanceOverride]) -> None:
    """
    Create instance directories and write torrc/privoxy config files.
    """
    ensure_dir(INSTANCES_DIR)
    
    for cfg in configs:
        write_instance_files(cfg, runtime, overrides.get(cfg.name))



def validate_init_inputs(args: argparse.Namespace) -> tuple[RuntimeOptions, dict[str, InstanceOverride], PolicyConfig, BinaryPaths, list[InstanceConfig]]:
    """
    Validate all init inputs and return parsed runtime/configs/paths.
    Raises CLIError on any validation failure.
    """
    paths = detect_binaries()


    if args.config:
        app_config = load_config_file(Path(args.config).expanduser())
        runtime = app_config.runtime
        overrides = {item.name: item for item in app_config.instance_overrides}
        policy = app_config.policy
    else:
        runtime = RuntimeOptions(
            count=args.count,
            socks_base=args.socks_base,
            control_base=args.control_base,
            privoxy_base=args.privoxy_base,
            use_privoxy=not args.no_privoxy,
            bridge_file=str(Path(args.bridge_file).expanduser()) if args.bridge_file else None,
            pluggable_transport=args.pluggable_transport,
            anonymity_level=args.anonymity_level,
            exit_nodes=args.exit_nodes,
            exclude_nodes=args.exclude_nodes,
            strict_nodes=args.strict_nodes,
            dns_port_base=args.dns_port_base,
            enable_dnsport=args.enable_dnsport,
            custom_tor_options=parse_tor_overrides(args.tor_opt),
            transport_plugin_path=args.transport_plugin_path,
        )
        overrides = {}
        policy = PolicyConfig()

    require_clean_port_range(runtime.socks_base, runtime.control_base, runtime.privoxy_base)
    if runtime.enable_dnsport and runtime.dns_port_base is not None:
        require_clean_port_range(runtime.dns_port_base)

    configs = [
        build_instance_config(idx=i, runtime=runtime, override=overrides.get(f"tor{i}"), paths=paths)
        for i in range(1, runtime.count + 1)
    ]

    require_privoxy = any(cfg.privoxy_port is not None for cfg in configs)
    require_obfs4 = any(cfg.transport_plugin_line and "obfs4" in cfg.transport_plugin_line for cfg in configs)
    if issues := validate_environment(
        paths, require_privoxy=require_privoxy, require_obfs4=require_obfs4
    ):
        raise CLIError("\n".join(issues))

    return runtime, overrides, policy, paths, configs



def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="multitor_macos_plus_v2.py",
        description="A macOS-native multi-Tor launcher with config files, policies, launchd, verify, obfs4 support, and traffic view.",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    sub = p.add_subparsers(dest="command", required=True)

    common_instance = argparse.ArgumentParser(add_help=False)
    common_instance.add_argument("-i", "--instance", default="", help="Instance number or name, e.g. 1 or tor1")

    config_example = sub.add_parser("config-example", help="Print or write an example JSON config.")
    config_example.add_argument("-o", "--output", default="")
    config_example.set_defaults(func=cmd_config_example)

    init = sub.add_parser("init", help="Create and start multiple Tor instances.")
    init.add_argument("--config", default="", help="Path to JSON config file.")
    init.add_argument("-n", "--count", type=int, default=4)
    init.add_argument("--socks-base", type=int, default=19050)
    init.add_argument("--control-base", type=int, default=19150)
    init.add_argument("--privoxy-base", type=int, default=18110)
    init.add_argument("--dns-port-base", type=int, default=15353)
    init.add_argument("--enable-dnsport", action="store_true")
    init.add_argument("--bridge-file", default="", help="File with one Bridge line per row.")
    init.add_argument("--pluggable-transport", default="")
    init.add_argument("--transport-plugin-path", default="")
    init.add_argument("--no-privoxy", action="store_true")
    init.add_argument("--force", action="store_true")
    init.add_argument(
        "--anonymity-level",
        choices=sorted(ANONYMITY_PROFILES.keys()),
        default="balanced",
    )
    init.add_argument("--exit-nodes", default="", help='Optional ExitNodes expression, e.g. "{us}"')
    init.add_argument("--exclude-nodes", default="", help='Optional ExcludeNodes expression.')
    init.add_argument("--strict-nodes", action="store_true")
    init.add_argument("--tor-opt", action="append", default=[], help="Extra torrc option as KEY=VALUE")
    init.set_defaults(func=cmd_init)

    validate = sub.add_parser("validate", help="Validate local environment and optional config/bridge wiring.")
    validate.add_argument("--config", default="")
    validate.add_argument("--use-privoxy", action="store_true")
    validate.add_argument("--bridge-file", default="")
    validate.add_argument("--pluggable-transport", default="")
    validate.add_argument("--transport-plugin-path", default="")
    validate.set_defaults(func=cmd_validate)

    kill = sub.add_parser("kill", help="Stop all tracked instances.")
    kill.set_defaults(func=cmd_kill)

    status = sub.add_parser("status", parents=[common_instance], help="Show status.")
    status.add_argument("--json", action="store_true", help="Emit structured JSON status output.")
    status.add_argument("--json-stream", action="store_true", help="Emit newline-delimited JSON status snapshots.")
    status.add_argument("--interval", type=float, default=5.0)
    status.set_defaults(func=cmd_status)

    new_id = sub.add_parser("new-id", parents=[common_instance], help="Signal NEWNYM.")
    new_id.set_defaults(func=cmd_new_id)

    verify = sub.add_parser("verify", parents=[common_instance], help="Verify Tor egress through Privoxy.")
    verify.add_argument("--json", action="store_true", help="Emit structured JSON verify output.")
    verify.set_defaults(func=cmd_verify)

    logs = sub.add_parser("logs", parents=[common_instance], help="Show recent logs for one instance.")
    logs.add_argument("-n", "--lines", type=int, default=60)
    logs.add_argument("--interval", type=float, default=1.0)
    logs.add_argument("--json-stream", action="store_true", help="Emit newline-delimited JSON log events.")
    logs.set_defaults(func=cmd_logs)

    traffic = sub.add_parser("traffic", parents=[common_instance], help="Lightweight live traffic view.")
    traffic.add_argument("--interval", type=float, default=1.0)
    traffic.add_argument("--width", type=int, default=32)
    traffic.add_argument("--json-stream", action="store_true", help="Emit newline-delimited JSON traffic snapshots.")
    traffic.set_defaults(func=cmd_traffic)

    open_nyx = sub.add_parser("nyx", parents=[common_instance], help="Open nyx for one instance if installed.")
    open_nyx.set_defaults(func=cmd_open_nyx)

    install_launchd = sub.add_parser("install-launchd", help="Install and bootstrap LaunchAgents for tracked instances.")
    install_launchd.set_defaults(func=cmd_install_launchd)

    uninstall_launchd = sub.add_parser("uninstall-launchd", help="Remove LaunchAgents for tracked instances.")
    uninstall_launchd.set_defaults(func=cmd_uninstall_launchd)

    policy_list = sub.add_parser("policy-list", help="List saved policy rules.")
    policy_list.set_defaults(func=cmd_policy_list)

    policy_resolve = sub.add_parser("policy-resolve", help="Resolve a policy target for an app/host/url.")
    policy_resolve.add_argument("--app", default="")
    policy_resolve.add_argument("--host", default="")
    policy_resolve.add_argument("--url", default="")
    policy_resolve.set_defaults(func=cmd_policy_resolve)

    policy_env = sub.add_parser("policy-env", help="Print export lines or JSON for resolved policy proxy env.")
    policy_env.add_argument("--app", default="")
    policy_env.add_argument("--host", default="")
    policy_env.add_argument("--url", default="")
    policy_env.add_argument("--format", choices=["shell", "json"], default="shell")
    policy_env.set_defaults(func=cmd_policy_env)

    policy_pac = sub.add_parser("policy-pac", help="Print or write a PAC file from saved policy rules.")
    policy_pac.add_argument("-o", "--output", default="")
    policy_pac.set_defaults(func=cmd_policy_pac)

    return p


def normalize_empty_strings(args: argparse.Namespace, names: list[str]) -> None:
    for name in names:
        if hasattr(args, name) and getattr(args, name) == "":
            setattr(args, name, None)


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    normalize_empty_strings(
        args,
        [
            "config",
            "bridge_file",
            "pluggable_transport",
            "transport_plugin_path",
            "exit_nodes",
            "exclude_nodes",
            "output",
            "app",
            "host",
            "url",
        ],
    )

    try:
        return int(args.func(args))
    except CLIError as exc:
        eprint(f"ERROR: {exc}")
        return 2
    except KeyboardInterrupt:
        eprint("\nInterrupted.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
