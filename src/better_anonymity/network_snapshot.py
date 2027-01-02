"""Pre-takeover macOS network proxy & DNS snapshot/restore (stdlib-only).

Captures custom per-service SOCKS/HTTP/HTTPS proxy and DNS settings before
Tor/Privoxy takeover and restores them cleanly, refusing to clobber an
active snapshot on repeated `snapshot` calls unless `--force` is passed.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_STATE_PATH = Path.home() / ".better-anonymity" / "network_snapshot.json"


def _run_networksetup(*args: str) -> tuple[int, str, str]:
    proc = subprocess.run(
        ["/usr/sbin/networksetup", *args],
        capture_output=True, text=True, check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def _atomic_write_json(state_path: Path, payload: dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(state_path.parent),
        prefix=f".{state_path.name}.",
        suffix=".tmp",
    )
    try:
        os.chmod(tmp_name, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
        os.replace(tmp_name, state_path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def list_network_services() -> list[str]:
    _rc, out, _err = _run_networksetup("-listallnetworkservices")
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
        _rc, dns_raw, _err = _run_networksetup("-getdnsservers", svc)
        dns_out = dns_raw.strip()
        dns = [] if "aren't any DNS" in dns_out or not dns_out else [
            ln.strip() for ln in dns_out.splitlines() if ln.strip()
        ]
        _, socks_out, _ = _run_networksetup("-getsocksfirewallproxy", svc)
        _, http_out, _ = _run_networksetup("-getwebproxy", svc)
        _, https_out, _ = _run_networksetup("-getsecurewebproxy", svc)
        snap[svc] = {
            "dns": dns,
            "socks": _parse_proxy(socks_out),
            "http": _parse_proxy(http_out),
            "https": _parse_proxy(https_out),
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
    _atomic_write_json(state_path, payload)
    return {"status": "saved", "active": True, "path": str(state_path), "services": payload["services"]}


def restore_snapshot(state_path: Path = DEFAULT_STATE_PATH, *, dry_run: bool = False) -> dict[str, Any]:
    if not state_path.exists():
        return {"status": "missing", "restored": 0, "errors": []}
    doc = json.loads(state_path.read_text(encoding="utf-8"))
    services: dict[str, dict[str, Any]] = doc.get("services", {})
    restored = 0
    errors: list[str] = []

    def _apply(*ns_args: str) -> bool:
        rc, out, err = _run_networksetup(*ns_args)
        if rc != 0:
            detail = (err or out or f"exit {rc}").strip()
            errors.append(f"networksetup {' '.join(ns_args)}: {detail}")
            return False
        return True

    for svc, cfg in services.items():
        if not dry_run:
            svc_ok = True
            dns = cfg.get("dns") or ["Empty"]
            if not _apply("-setdnsservers", svc, *dns):
                svc_ok = False
            for key, set_flag, state_flag in (
                ("socks", "-setsocksfirewallproxy", "-setsocksfirewallproxystate"),
                ("http", "-setwebproxy", "-setwebproxystate"),
                ("https", "-setsecurewebproxy", "-setsecurewebproxystate"),
            ):
                p = cfg.get(key) or {}
                if p.get("enabled") and p.get("server"):
                    if not _apply(set_flag, svc, str(p["server"]), str(p.get("port", "0"))):
                        svc_ok = False
                    if not _apply(state_flag, svc, "on"):
                        svc_ok = False
                else:
                    if not _apply(state_flag, svc, "off"):
                        svc_ok = False
            if svc_ok:
                restored += 1
        else:
            restored += 1
    if not dry_run:
        if errors:
            doc["active"] = True
            doc["last_restore_errors"] = errors
        else:
            doc["active"] = False
            doc["restored_at"] = datetime.now(timezone.utc).isoformat()
            doc.pop("last_restore_errors", None)
        _atomic_write_json(state_path, doc)
    status = "dry_run" if dry_run else ("failed" if errors else "restored")
    return {"status": status, "restored": restored, "errors": errors}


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
    if args.action == "restore" and res.get("errors"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
