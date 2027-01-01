#!/bin/bash

# tests/unit_state_undo.sh
# Finding 23 regression: undo state must not be lossy.
#  - multi-line values (DNS server list) round-trip whole
#  - duplicate keys: last write wins
#  - capture-once: re-running setup keeps the original snapshot
#  - uninstall alias marker matches what the installer writes
# Hermetic: sandboxed HOME, mocked host commands.

source "$(dirname "$0")/test_framework.sh"

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export ROOT_DIR
TEST_HOME="$(mktemp -d)"
trap 'rm -rf "$TEST_HOME"' EXIT
export HOME="$TEST_HOME"

info() { echo "INFO: $*"; }
warn() { echo "WARN: $*"; }
error() { echo "ERROR: $*"; }
success() { echo "SUCCESS: $*"; }
header() { echo "HEADER: $*"; }
section() { echo "SECTION: $*"; }
execute_sudo() { echo "SUDO_EXEC: $*"; }
execute_brew() { echo "BREW_EXEC: $*"; }
sed_in_place() {
    if sed --version 2>/dev/null | grep -q GNU; then
        sed -i "$1" "$2"
    else
        sed -i '' "$1" "$2"
    fi
}

source "$ROOT_DIR/lib/lifecycle.sh"

start_suite "State encoding (multi-line, last-wins)"

mkdir -p "$HOME/.better-anonymity/state"
save_state_var "STATE_DNS" "9.9.9.9
149.112.112.112"
assert_equals "9.9.9.9
149.112.112.112" "$(get_state_var STATE_DNS)" "Multi-line DNS value round-trips whole"

save_state_var "STATE_FLAG" "enabled"
save_state_var "STATE_FLAG" "__MISSING__"
assert_equals "__MISSING__" "$(get_state_var STATE_FLAG)" "Duplicate keys: last write wins"

save_state_var "STATE_QUOTED" 'a "quoted" \ value'
assert_equals 'a "quoted" \ value' "$(get_state_var STATE_QUOTED)" "Quotes/backslashes round-trip"

# Legacy plain values (pre-encoding state files) still read.
echo 'STATE_LEGACY="plain value"' >> "$HOME/.better-anonymity/state/restore_state.env"
assert_equals "plain value" "$(get_state_var STATE_LEGACY)" "Legacy plain state values readable"

start_suite "Capture-once"

# Host command mocks for capture.
scutil() { echo "OriginalMac"; }
networksetup() { echo "9.9.9.9"; }
defaults() { return 1; }
systemsetup() { echo "Remote Login: Off"; }
brew() { echo "Analytics are disabled."; }
SOCKETFILTERFW_CMD="/nonexistent/socketfilterfw"
export SOCKETFILTERFW_CMD

rm -rf "$HOME/.better-anonymity"
lifecycle_capture_state >/dev/null 2>&1
assert_equals "OriginalMac" "$(get_state_var STATE_HOSTNAME)" "First capture records hostname"

# Simulate hardened machine + setup re-run: snapshot must not move.
scutil() { echo "HardenedMac"; }
lifecycle_capture_state >/dev/null 2>&1
assert_equals "OriginalMac" "$(get_state_var STATE_HOSTNAME)" "Re-capture keeps original snapshot (capture-once)"

start_suite "Uninstall alias marker"

# Reproduce exactly what lifecycle_install_cli appends.
printf '# user zshrc\nexport EDITOR=vim\n\n# Better Anonymity Aliases\n[ -f "%s/.better-anonymity/.cli_aliases" ] && source "%s/.better-anonymity/.cli_aliases"\n' \
    "$HOME" "$HOME" > "$HOME/.zshrc"
ask_confirmation() { return 0; }
ask_confirmation_with_info() { return 0; }
SCRIPT_PATH="$ROOT_DIR/bin/better-anonymity"
export SCRIPT_PATH
# Decline nothing, but keep the state dir removal from hiding the
# profile assertions: uninstall asks in order shims/restore/aliases/
# tools/files/state; HOME is sandboxed so all-yes is safe. The
# profile file lives in HOME root and survives state-dir removal.
lifecycle_uninstall >/dev/null 2>&1
if grep -q "cli_aliases" "$HOME/.zshrc"; then
    fail "Uninstall must remove the alias source line"
else
    pass "Uninstall removes the alias source line"
fi
if grep -q "# Better Anonymity Aliases" "$HOME/.zshrc"; then
    fail "Uninstall must remove the alias marker comment"
else
    pass "Uninstall removes the alias marker comment"
fi
if grep -q "export EDITOR=vim" "$HOME/.zshrc"; then
    pass "Uninstall leaves user profile content intact"
else
    fail "Uninstall clobbered user profile content"
fi

end_suite
