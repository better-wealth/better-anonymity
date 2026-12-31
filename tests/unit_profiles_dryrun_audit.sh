#!/bin/bash

# tests/unit_profiles_dryrun_audit.sh
# Mocked/sandboxed tests for safer defaults, profiles, --dry-run and
# the unified audit command. No hardening command is ever executed:
# macOS tools are stubbed, HOME/config are temp dirs, and dry-run CLI
# invocations run with logging PATH stubs for mutating tools.

# shellcheck source=/dev/null
source "$(dirname "$0")/test_framework.sh"

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
export ROOT_DIR
CLI_BIN="$ROOT_DIR/bin/better-anonymity"

TEST_TMP="$(mktemp -d "${TMPDIR:-/tmp}/ba-features-test.XXXXXX")"
trap 'rm -rf "$TEST_TMP"' EXIT

# test_framework exports a sudo() function; drop it so PATH stubs below
# are what subprocesses would resolve.
unset -f sudo

start_suite "Profiles, Dry-Run, Audit"

# ---------------------------------------------------------------------
# 1. Safer defaults in shipped config/settings.json
# ---------------------------------------------------------------------
SETTINGS_CHECK="$(python3 - "$ROOT_DIR/config/settings.json" <<'PYEOF'
import json
import sys

data = json.load(open(sys.argv[1]))
hardening = data["hardening"]
safer_off = ["disable_ipv6", "anonymize_hostname", "remove_guest",
             "secure_sudoers"]
ok = data.get("profile") == "balanced"
ok = ok and all(hardening[key] is False for key in safer_off)
ok = ok and hardening["ensure_lockdown"] is False
ok = ok and hardening["enable_firewall"] is True
ok = ok and hardening["ensure_filevault"] is True
print("ok" if ok else "bad")
PYEOF
)"
assert_equals "ok" "$SETTINGS_CHECK" \
    "settings.json: balanced profile, four disruptive settings OFF"

# ---------------------------------------------------------------------
# 2. Profile preset matrix + resolution precedence
# ---------------------------------------------------------------------
# Minimal core stubs: profiles.sh/dryrun.sh/audit.sh only need logging
# helpers and config_get (provided by core.sh in production).
info() { echo "INFO: $*"; }
warn() { echo "WARN: $*"; }
error() { echo "ERROR: $*" >&2; }
CONFIG_DIR="$ROOT_DIR/config"
export CONFIG_DIR
# shellcheck source=/dev/null
source "$ROOT_DIR/lib/core.sh"
# shellcheck source=/dev/null
source "$ROOT_DIR/lib/profiles.sh"
# shellcheck source=/dev/null
source "$ROOT_DIR/lib/dryrun.sh"
# shellcheck source=/dev/null
source "$ROOT_DIR/lib/audit.sh"

for key in disable_ipv6 anonymize_hostname remove_guest secure_sudoers; do
    assert_equals "false" "$(profile_setting_value balanced "$key")" \
        "balanced: $key off"
    assert_equals "true" "$(profile_setting_value aggressive "$key")" \
        "aggressive: $key on (previous defaults)"
    assert_equals "true" "$(profile_setting_value lockdown "$key")" \
        "lockdown: $key on"
done
assert_equals "false" "$(profile_setting_value balanced ensure_lockdown)" \
    "balanced: ensure_lockdown off"
assert_equals "false" "$(profile_setting_value aggressive ensure_lockdown)" \
    "aggressive: ensure_lockdown off"
assert_equals "true" "$(profile_setting_value lockdown ensure_lockdown)" \
    "lockdown: ensure_lockdown on"
assert_equals "true" "$(profile_setting_value balanced enable_firewall)" \
    "balanced: enable_firewall still on"

mkdir -p "$TEST_TMP/config"
cat > "$TEST_TMP/config/settings.json" <<'EOF'
{"profile": "aggressive", "hardening": {"disable_ipv6": false, "custom_key": true}}
EOF
echo "asset" > "$TEST_TMP/config/hosts"

profile_resolve "" "$TEST_TMP/config/settings.json"
assert_equals "aggressive" "$BA_PROFILE" "config profile used when no flag/env"
assert_equals "0" "$BA_PROFILE_AUTHORITATIVE" "config profile is not authoritative"

BETTER_ANONYMITY_PROFILE="lockdown" profile_resolve "" "$TEST_TMP/config/settings.json"
assert_equals "lockdown" "$BA_PROFILE" "env profile beats config profile"
assert_equals "1" "$BA_PROFILE_AUTHORITATIVE" "env profile is authoritative"

BETTER_ANONYMITY_PROFILE="lockdown" profile_resolve "balanced" "$TEST_TMP/config/settings.json"
assert_equals "balanced" "$BA_PROFILE" "--profile flag beats env and config"

if profile_resolve "bogus" "$TEST_TMP/config/settings.json" 2>/dev/null; then
    fail "unknown profile must be rejected"
else
    pass "unknown profile must be rejected"
fi

# ---------------------------------------------------------------------
# 3. Materialization: effective settings, original file untouched
# ---------------------------------------------------------------------
ORIGINAL_SUM="$(python3 -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$TEST_TMP/config/settings.json")"

CONFIG_DIR="$TEST_TMP/config"
profile_resolve "" "$TEST_TMP/config/settings.json"   # aggressive, base layer
profile_materialize_config_dir
# Explicit file value overrides config-selected preset...
assert_equals "false" "$(config_get hardening disable_ipv6 true)" \
    "materialize (config profile): explicit file value wins over preset"
# ...while missing keys take preset values (no aggressive call-site fallback).
assert_equals "true" "$(config_get hardening secure_sudoers false)" \
    "materialize (config profile): missing key takes preset value"
assert_equals "true" "$(config_get hardening custom_key false)" \
    "materialize: unknown hardening keys preserved"
assert_file_exists "$CONFIG_DIR/hosts" \
    "materialize: other config assets symlinked into effective config dir"
profile_cleanup
CONFIG_DIR="$TEST_TMP/config"

profile_resolve "lockdown" "$TEST_TMP/config/settings.json"  # authoritative
profile_materialize_config_dir
assert_equals "true" "$(config_get hardening disable_ipv6 false)" \
    "materialize (--profile lockdown): preset wins over explicit file value"
assert_equals "true" "$(config_get hardening ensure_lockdown false)" \
    "materialize (--profile lockdown): ensure_lockdown on"
profile_cleanup
CONFIG_DIR="$TEST_TMP/config"

NEW_SUM="$(python3 -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$TEST_TMP/config/settings.json")"
assert_equals "$ORIGINAL_SUM" "$NEW_SUM" \
    "materialize never modifies the real settings.json"

# Missing keys under balanced must not fall back to old defaults.
mkdir -p "$TEST_TMP/empty-config"
echo '{"profile": "balanced", "hardening": {}}' > "$TEST_TMP/empty-config/settings.json"
CONFIG_DIR="$TEST_TMP/empty-config"
profile_resolve "" "$TEST_TMP/empty-config/settings.json"
profile_materialize_config_dir
assert_equals "false" "$(config_get hardening disable_ipv6 true)" \
    "balanced + missing key: disable_ipv6 resolves false, not call-site default"
profile_cleanup
CONFIG_DIR="$ROOT_DIR/config"

# ---------------------------------------------------------------------
# 4. run_cmd + hooks: dry-run prints, never executes
# ---------------------------------------------------------------------
SENTINEL="$TEST_TMP/sentinel"
BETTER_ANONYMITY_DRY_RUN=1 run_cmd touch "$SENTINEL" > "$TEST_TMP/run_cmd.out"
if [ -e "$SENTINEL" ]; then
    fail "run_cmd in dry-run must not execute"
else
    pass "run_cmd in dry-run must not execute"
fi
assert_contains "$(cat "$TEST_TMP/run_cmd.out")" "[DRY-RUN] would run: touch" \
    "run_cmd in dry-run prints the quoted command"

BETTER_ANONYMITY_DRY_RUN=0 run_cmd touch "$SENTINEL"
assert_file_exists "$SENTINEL" "run_cmd outside dry-run executes"
rm -f "$SENTINEL"

dryrun_install_hooks
execute_sudo "test step" touch "$SENTINEL" > "$TEST_TMP/hook.out"
if [ -e "$SENTINEL" ]; then
    fail "execute_sudo hook in dry-run must not execute"
else
    pass "execute_sudo hook in dry-run must not execute"
fi
assert_contains "$(cat "$TEST_TMP/hook.out")" "would run with sudo (test step)" \
    "execute_sudo hook prints description and command"

# ---------------------------------------------------------------------
# 5. CLI dry-run: no mutation (logging PATH stubs + sentinel HOME)
# ---------------------------------------------------------------------
STUB_BIN="$TEST_TMP/stub-bin"
FAKE_HOME="$TEST_TMP/fake-home"
mkdir -p "$STUB_BIN" "$FAKE_HOME"
STUB_LOG="$TEST_TMP/stub-calls.log"
: > "$STUB_LOG"
for tool in sudo defaults networksetup scutil brew launchctl pmset killall \
            fdesetup csrutil spctl dscl systemsetup; do
    cat > "$STUB_BIN/$tool" <<EOF
#!/bin/bash
echo "$tool \$*" >> "$STUB_LOG"
exit 99
EOF
    chmod +x "$STUB_BIN/$tool"
done

SETTINGS_SUM_BEFORE="$(python3 -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$ROOT_DIR/config/settings.json")"

DRY_OUT="$(HOME="$FAKE_HOME" PATH="$STUB_BIN:$PATH" "$CLI_BIN" --dry-run harden 2>&1)"
DRY_RC=$?
assert_equals "0" "$DRY_RC" "CLI --dry-run harden exits 0"
assert_contains "$DRY_OUT" "skipped:   hardening_disable_ipv6" \
    "CLI --dry-run harden (balanced) skips disable_ipv6"
assert_contains "$DRY_OUT" "would run: hardening_enable_firewall" \
    "CLI --dry-run harden (balanced) lists enabled steps"
assert_contains "$DRY_OUT" "nothing was applied" \
    "CLI --dry-run states nothing was applied"

HOME="$FAKE_HOME" PATH="$STUB_BIN:$PATH" "$CLI_BIN" --profile lockdown --dry-run harden > "$TEST_TMP/lockdown.out" 2>&1
assert_contains "$(cat "$TEST_TMP/lockdown.out")" "would run: hardening_ensure_lockdown" \
    "CLI --profile lockdown --dry-run harden includes Lockdown Mode"
assert_contains "$(cat "$TEST_TMP/lockdown.out")" "would run: hardening_secure_sudoers" \
    "CLI --profile lockdown --dry-run harden includes secure_sudoers"

HOME="$FAKE_HOME" PATH="$STUB_BIN:$PATH" "$CLI_BIN" --dry-run cleanup > "$TEST_TMP/cleanup.out" 2>&1
assert_contains "$(cat "$TEST_TMP/cleanup.out")" "nothing deleted" \
    "CLI --dry-run cleanup prints plan instead of deleting"

HOME="$FAKE_HOME" PATH="$STUB_BIN:$PATH" "$CLI_BIN" --dry-run dns quad9 > "$TEST_TMP/dns.out" 2>&1
assert_contains "$(cat "$TEST_TMP/dns.out")" "-setdnsservers" \
    "CLI --dry-run dns prints the networksetup command"
assert_contains "$(cat "$TEST_TMP/dns.out")" "9.9.9.9" \
    "CLI --dry-run dns quad9 shows Quad9 servers"

if HOME="$FAKE_HOME" PATH="$STUB_BIN:$PATH" "$CLI_BIN" --dry-run dns bogus >/dev/null 2>&1; then
    fail "CLI --dry-run dns with unknown provider must fail"
else
    pass "CLI --dry-run dns with unknown provider must fail"
fi

BETTER_ANONYMITY_DRY_RUN=1 HOME="$FAKE_HOME" PATH="$STUB_BIN:$PATH" \
    "$CLI_BIN" misc-harden > "$TEST_TMP/misc.out" 2>&1
assert_contains "$(cat "$TEST_TMP/misc.out")" "skipped:   hardening_secure_sudoers" \
    "BETTER_ANONYMITY_DRY_RUN=1 alone triggers dry-run (balanced misc-harden)"

assert_equals "" "$(cat "$STUB_LOG")" \
    "dry-run CLI never invoked sudo/defaults/networksetup/etc."
if [ -n "$(find "$FAKE_HOME" -mindepth 1 -print -quit)" ]; then
    fail "dry-run CLI created files under HOME"
else
    pass "dry-run CLI created no files under HOME"
fi
SETTINGS_SUM_AFTER="$(python3 -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$ROOT_DIR/config/settings.json")"
assert_equals "$SETTINGS_SUM_BEFORE" "$SETTINGS_SUM_AFTER" \
    "dry-run CLI left config/settings.json unchanged"

# ---------------------------------------------------------------------
# 6. CLI profiles / help / unknown command
# ---------------------------------------------------------------------
PROFILES_OUT="$("$CLI_BIN" profiles 2>&1)"
assert_contains "$PROFILES_OUT" "balanced (active" "CLI profiles shows active profile"
assert_contains "$PROFILES_OUT" "[off] disable_ipv6" "CLI profiles shows safer defaults off"

if "$CLI_BIN" --profile bogus profiles >/dev/null 2>&1; then
    fail "CLI --profile bogus must fail"
else
    pass "CLI --profile bogus must fail"
fi

HELP_OUT="$("$CLI_BIN" --help 2>&1)"
assert_contains "$HELP_OUT" "--dry-run" "help documents --dry-run"
assert_contains "$HELP_OUT" "--profile" "help documents --profile"
assert_contains "$HELP_OUT" "audit" "help documents audit command"

if "$CLI_BIN" no-such-command >/dev/null 2>&1; then
    fail "unknown command must fail"
else
    pass "unknown command must fail"
fi

# ---------------------------------------------------------------------
# 7. Audit with stubbed macOS commands: scoring + exports
# ---------------------------------------------------------------------
MOCK_FW="on"
MOCK_DNS="9.9.9.9"
SOCKETFILTERFW_CMD="mock_socketfilterfw"
mock_socketfilterfw() {
    case "$1" in
        --getglobalstate) [ "$MOCK_FW" = "on" ] && echo "Firewall is enabled." || echo "Firewall is disabled." ;;
        --getstealthmode) echo "Stealth mode enabled" ;;
    esac
}
fdesetup() { echo "FileVault is On."; }
csrutil() { echo "System Integrity Protection status: enabled."; }
spctl() { echo "assessments enabled"; }
brew() { echo "Analytics are disabled."; }
scutil() {
    case "$1" in
        --get) echo "Mac" ;;
        --dns) echo "nameserver[0] : 127.0.0.1" ;;
    esac
}
defaults() {
    if [ "$1" = "-currentHost" ]; then
        echo "600"
        return 0
    fi
    case "$2 $3" in
        ".GlobalPreferences.plist LDMStatus") echo "1" ;;
        *autoLoginUser) return 1 ;;
        *SecureKeyboardEntry) echo "1" ;;
        *AutoSubmit) echo "0" ;;
        *forceLimitAdTracking) echo "1" ;;
        *AutomaticCheckEnabled) echo "1" ;;
        *AutoUpdate) echo "1" ;;
        *) return 1 ;;
    esac
}
networksetup() {
    case "$1" in
        -getdnsservers) echo "$MOCK_DNS" ;;
        -getwebproxy|-getsecurewebproxy)
            printf 'Enabled: Yes\nServer: 127.0.0.1\nPort: 8118\n' ;;
        -getsocksfirewallproxy)
            printf 'Enabled: Yes\nServer: 127.0.0.1\nPort: 9050\n' ;;
        -getinfo) printf 'IPv6: Off\n' ;;
    esac
}
dig() {
    case "$*" in
        *dnssec-failed*) echo "status: SERVFAIL" ;;
        *) echo "status: NOERROR flags: qr rd ra ad" ;;
    esac
}
tor() { :; }
i2p() { :; }
privoxy() { :; }
gpg() { :; }

mkdir -p "$TEST_TMP/apps/Tor Browser.app" "$TEST_TMP/apps/Signal.app" \
    "$TEST_TMP/apps/KeePassXC.app" "$TEST_TMP/ff/abc.default"
echo "// hardened" > "$TEST_TMP/ff/abc.default/user.js"
BA_AUDIT_APP_DIRS="$TEST_TMP/apps"
BA_AUDIT_FIREFOX_PROFILES="$TEST_TMP/ff"
PLATFORM_ACTIVE_SERVICE="Wi-Fi"
BA_PROFILE="balanced"
BA_PROFILE_SOURCE="test"
export BA_AUDIT_APP_DIRS BA_AUDIT_FIREFOX_PROFILES PLATFORM_ACTIVE_SERVICE
export BA_PROFILE BA_PROFILE_SOURCE SOCKETFILTERFW_CMD

AUDIT_TEXT="$(audit_run)"
assert_contains "$AUDIT_TEXT" "Score: 100/100" "audit: all-pass stubs score 100"
assert_contains "$AUDIT_TEXT" "[PASS] (security) Application Firewall enabled" \
    "audit: firewall check present"
assert_contains "$AUDIT_TEXT" "[PASS] (dns) Encrypted/local DNS servers" \
    "audit: DNS check present"
assert_contains "$AUDIT_TEXT" "nothing was changed" \
    "audit: states it is read-only"

AUDIT_JSON="$(audit_run --format json)"
JSON_CHECK="$(printf '%s' "$AUDIT_JSON" | python3 -c "
import json, sys
d = json.load(sys.stdin)
ids = {c['id']: c['status'] for c in d['checks']}
ok = d['score'] == 100 and d['grade'] == 'A'
ok = ok and d['counts']['skip'] == 2  # DNSSEC not probed without --dnssec
ok = ok and ids['firewall'] == 'pass' and ids['dns_servers'] == 'pass'
ok = ok and d['categories']['security']['score'] == 100
ok = ok and all(c['remediation'] for c in d['checks'])
print('ok' if ok else 'bad')
")"
assert_equals "ok" "$JSON_CHECK" "audit: JSON export parses with score/counts/checks"

AUDIT_MD="$(audit_run --format markdown)"
assert_contains "$AUDIT_MD" "# better-anonymity audit" "audit: Markdown export header"
assert_contains "$AUDIT_MD" "| pass | security |" "audit: Markdown export table rows"

AUDIT_DNSSEC="$(audit_run --dnssec)"
assert_contains "$AUDIT_DNSSEC" "[PASS] (dns) DNSSEC valid signature accepted" \
    "audit --dnssec probes local resolver (stubbed dig)"

audit_run --format json --output "$TEST_TMP/report.json" > "$TEST_TMP/output.out"
assert_file_exists "$TEST_TMP/report.json" "audit --output writes the report file"

BETTER_ANONYMITY_DRY_RUN=1 audit_run --format json \
    --output "$TEST_TMP/report-dry.json" > "$TEST_TMP/output-dry.out"
if [ -e "$TEST_TMP/report-dry.json" ]; then
    fail "audit --output in dry-run must not write"
else
    pass "audit --output in dry-run must not write"
fi
assert_contains "$(cat "$TEST_TMP/output-dry.out")" "would write audit report" \
    "audit --output in dry-run prints would-write note"

if audit_run --format bogus >/dev/null 2>&1; then
    fail "audit --format bogus must fail"
else
    pass "audit --format bogus must fail"
fi

# Degraded posture: firewall off + ISP DNS -> fails with remediation.
MOCK_FW="off"
MOCK_DNS=""
AUDIT_BAD="$(audit_run)"
assert_contains "$AUDIT_BAD" "[FAIL] (security) Application Firewall enabled" \
    "audit: disabled firewall fails"
assert_contains "$AUDIT_BAD" "Fix: Run 'better-anonymity --dry-run harden'" \
    "audit: failures carry remediation hints"
assert_contains "$AUDIT_BAD" "[FAIL] (dns) Encrypted/local DNS servers" \
    "audit: missing DNS servers fail"

# CLI audit JSON must be machine-readable on stdout.
CLI_JSON="$("$CLI_BIN" audit --format json 2>/dev/null)"
CLI_JSON_CHECK="$(printf '%s' "$CLI_JSON" | python3 -c "
import json, sys
d = json.load(sys.stdin)
print('ok' if d['profile'] == 'balanced' and len(d['checks']) >= 20 else 'bad')
")"
assert_equals "ok" "$CLI_JSON_CHECK" "CLI audit --format json emits clean JSON on stdout"

end_suite
