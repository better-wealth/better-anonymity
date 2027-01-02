from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

TRANSPORT_BINARY_CANDIDATES: dict[str, list[str]] = {
    'obfs4': ['obfs4proxy'],
    'snowflake': ['snowflake-client', 'snowflake'],
    'meek_lite': ['meek-client', 'meek-client-torbrowser', 'meek-client-torbrowser-go', 'meek-client-go', 'meek'],
}

TRANSPORT_INSTALL_COMMANDS: dict[str, str] = {
    'obfs4': 'brew install obfs4proxy',
    'snowflake': 'brew install snowflake',
    'meek_lite': 'brew install meek',
}

COMMON_EXEC_DIRS = [
    '/opt/homebrew/bin',
    '/usr/local/bin',
    '/usr/bin',
    '/bin',
]


def normalize_transport_name(raw: str | None) -> str:
    value = (raw or 'none').strip().lower()
    aliases = {
        'none': 'none',
        'direct': 'none',
        'obfs4': 'obfs4',
        'snowflake': 'snowflake',
        'meek': 'meek_lite',
        'meek_lite': 'meek_lite',
        'meek-lite': 'meek_lite',
    }
    return aliases.get(value, value)


def classify_bridge_line(raw_line: str) -> str:
    line = raw_line.strip()
    if line.lower().startswith('bridge '):
        line = line[7:].strip()
    if not line:
        return 'direct'
    token = line.split()[0].strip().lower()
    if token == 'meek':
        return 'meek_lite'
    if token in {'obfs4', 'snowflake', 'meek_lite'}:
        return token
    return 'direct'


def _is_executable(path_value: str | None) -> bool:
    if not path_value:
        return False
    return os.path.isfile(path_value) and os.access(path_value, os.X_OK)


def discover_transport_binaries(
    *,
    configured_paths: dict[str, str] | None = None,
    extra_search_dirs: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    configured_paths = configured_paths or {}
    search_dirs = [*COMMON_EXEC_DIRS]
    if extra_search_dirs:
        for entry in extra_search_dirs:
            if entry and entry not in search_dirs:
                search_dirs.append(entry)

    discovery: dict[str, dict[str, Any]] = {}
    for transport, binary_names in TRANSPORT_BINARY_CANDIDATES.items():
        configured_path = configured_paths.get(transport, '').strip()
        candidate_paths: list[str] = []

        if configured_path:
            candidate_paths.append(configured_path)
            configured_parent = str(Path(configured_path).expanduser().resolve().parent)
            if configured_parent not in search_dirs:
                search_dirs.append(configured_parent)

        for name in binary_names:
            which_match = shutil.which(name)
            if which_match:
                candidate_paths.append(which_match)
            for directory in search_dirs:
                candidate_paths.append(str(Path(directory) / name))

        deduped_candidates: list[str] = []
        seen: set[str] = set()
        for candidate in candidate_paths:
            normalized = str(Path(candidate).expanduser())
            if normalized not in seen:
                seen.add(normalized)
                deduped_candidates.append(normalized)

        resolved_path = next((candidate for candidate in deduped_candidates if _is_executable(candidate)), '')
        discovery[transport] = {
            'transport': transport,
            'available': bool(resolved_path),
            'resolvedPath': resolved_path,
            'configuredPath': configured_path,
            'configuredPathValid': _is_executable(configured_path),
            'candidatePaths': deduped_candidates,
            'installCommand': TRANSPORT_INSTALL_COMMANDS.get(transport, ''),
        }

    return discovery


def inspect_transports(
    *,
    configured_paths: dict[str, str] | None = None,
    extra_search_dirs: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Return a JSON-serializable summary of available pluggable transport binaries."""
    return discover_transport_binaries(
        configured_paths=configured_paths,
        extra_search_dirs=extra_search_dirs,
    )
