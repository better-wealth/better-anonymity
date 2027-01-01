# Better Anonymity — Agent Guide

- **Canonical repo:** `better-wealth/better-anonymity` (macOS Bash CLI + Python pip shim).
- **Verification commands:**
  - Regression suite: `bash tests/run_tests.sh`
  - Formula syntax: `ruby -c Formula/better-anonymity.rb`
  - PF ruleset check (never load without validating): `pfctl -nf <staged_pf.conf>`
- **Security invariants:**
  - Root-owned LaunchDaemons must execute only `root:wheel` (`go-w`) staged scripts under `/Library/Application Support/BetterAnonymity`, never user-writable repo paths.
  - Never use predictable `/tmp` paths; always use `mktemp ...XXXXXX`.
  - Validate `/etc/pf.conf` edits with `pfctl -nf` (`table` before `scrub-anchor`, `block drop` after translation/anchors) and `/etc/sudoers.d/*` with `visudo -cf` before `install`.
  - Keep `VERSION` bundled in the Python wheel (`setup.py` + `setup.cfg`).
