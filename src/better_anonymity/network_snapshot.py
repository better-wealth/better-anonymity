"""Pre-takeover macOS network proxy & DNS snapshot/restore (stdlib-only).

Captures custom per-service SOCKS/HTTP/HTTPS proxy and DNS settings before
Tor/Privoxy takeover and restores them cleanly, refusing to clobber an
active snapshot on repeated `snapshot` calls unless `--force` is passed.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_STATE_PATH = Path.home() / ".better-anonymity" / "network_snapshot.json"


def _run_networksetup(*args: str) -> str:
    proc = subprocess.run(
        ["/usr/sbin/networksetup", *args],
        capture_output=True, text=True, check=False,
    )
    return proc.stdout


def list_network_services() -> list[str]:
    out = _run_networksetup("-listallnetworkservices")
    services: list[str] = []
    for line in out.splitlines()[1:]:
        s = line.strip()
        if not s or s.startswith("*"):
            continue
        services.append(s)
    return services


def _parse_proxy(out: str) -> dict[str, Any]:
    data: dict[str, str] = {}
    for line in out.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            data[k.strip().lower()] = v.strip()
    return {
        "enabled": data.get("enabled", "No").lower() == "yes",
        "server": data.get("server", ""),
        "port": data.get("port", "0"),
    }


def capture_services(services: list[str] | None = None) -> dict[str, dict[str, Any]]:
    names = services if services is not None else list_network_services()
    snap: dict[str, dict[str, Any]] = {}
    for svc in names:
        dns_out = _run_networksetup("-getdnsservers", svc).strip()
        dns = [] if "aren't any DNS" in dns_out or not dns_out else [
            ln.strip() for ln in dns_out.splitlines() if ln.strip()
        ]
        snap[svc] = {
            "dns": dns,
            "socks": _parse_proxy(_run_networksetup("-getsocksfirewallproxy", svc)),
            "http": _parse_proxy(_run_networksetup("-getwebproxy", svc)),
            "https": _parse_proxy(_run_networksetup("-getsecurewebproxy", svc)),
        }
    return snap


def save_snapshot(
    state_path: Path = DEFAULT_STATE_PATH,
    *,
    services: dict[str, dict[str, Any]] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Save network state with 0600 permissions; refuses to clobber active snapshot."""
    if state_path.exists() and not force:
        existing = json.loads(state_path.read_text(encoding="utf-8"))
        if existing.get("active"):
            return {"status": "preserved", "active": True, "path": str(state_path), "services": existing.get("services", {})}
    payload = {
        "active": True,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "services": services if services is not None else capture_services(),
    }
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, state_path)
    return {"status": "saved", "active": True, "path": str(state_path), "services": payload["services"]}


def restore_snapshot(state_path: Path = DEFAULT_STATE_PATH, *, dry_run: bool = False) -> dict[str, Any]:
    if not state_path.exists():
        return {"status": "missing", "restored": 0}
    doc = json.loads(state_path.read_text(encoding="utf-8"))
    services: dict[str, dict[str, Any]] = doc.get("services", {})
    restored = 0
    for svc, cfg in services.items():
        if not dry_run:
            dns = cfg.get("dns") or ["Empty"]
            _run_networksetup("-setdnsservers", svc, *dns)
            for key, set_flag, state_flag in (
                ("socks", "-setsocksfirewallproxy", "-setsocksfirewallproxystate"),
                ("http", "-setwebproxy", "-setwebproxystate"),
                ("https", "-setsecurewebproxy", "-setsecurewebproxystate"),
            ):
                p = cfg.get(key) or {}
                if p.get("enabled") and p.get("server"):
                    _run_networksetup(set_flag, svc, str(p["server"]), str(p.get("port", "0")))
                    _run_networksetup(state_flag, svc, "on")
                else:
                    _run_networksetup(state_flag, svc, "off")
        restored += 1
    if not dry_run:
        doc["active"] = False
        doc["restored_at"] = datetime.now(timezone.utc).isoformat()
        state_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return {"status": "restored" if not dry_run else "dry_run", "restored": restored}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="macOS pre-takeover network snapshot/restore")
    ap.add_argument("action", choices=["save", "restore", "status"])
    ap.add_argument("--state", default=str(DEFAULT_STATE_PATH))
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    path = Path(args.state)
    if args.action == "save":
        res = save_snapshot(path, force=args.force)
    elif args.action == "restore":
        res = restore_snapshot(path, dry_run=args.dry_run)
    else:
        res = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"active": False}
    print(json.dumps(res, indent=2 if not args.json else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
