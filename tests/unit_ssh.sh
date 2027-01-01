#!/bin/bash

# tests/unit_ssh.sh
# Unit tests for SSH Logic (Status Checking)

source "$(dirname "$0")/test_framework.sh"

# Helper functions for reporting
pass() { echo -e "${GREEN}[PASS]${NC} $1"; ((PASSED++)); }
fail() { echo -e "${RED}[FAIL]${NC} $1"; ((FAILED++)); }

# Mocks
info() { echo "INFO: $*"; }
warn() { echo "WARN: $*"; }
success() { echo "SUCCESS: $*"; }

# Mock sudo: Fail by default (simulating non-root with no password)
sudo() {
    return 1
}

# Mock launchctl
# We verify fallback logic by controlling output
launchctl() {
    if [[ "$1" == "list" ]] && [[ "$2" == "com.openssh.sshd" ]]; then
        if [ "$MOCK_LAUNCHCTL_SSH" == "on" ]; then
            return 0
        else
            return 1
        fi
    fi
    return 1
}

# Mock check_port (lib/core.sh usually provides this, we mock for isolation)
check_port() {
    if [ "$MOCK_PORT_SSH" == "on" ]; then return 0; else return 1; fi
}


start_suite "SSH Status Logic"

# Source library
# We need to make sure core.sh is not re-sourcing check_port if we mocked it,
# but lib/ssh.sh doesn't source core.sh itself usually, better-anonymity main does.
# We will define CORE mocks if needed.
source "$(dirname "$0")/../lib/ssh.sh"

# Test 1: Sudo fails, Launchctl succeeds (Service On)
# ---------------------------------------------------
MOCK_LAUNCHCTL_SSH="on"
MOCK_PORT_SSH="off"

OUTPUT=$(ssh_check_sshd_status)
if echo "$OUTPUT" | grep -q "Remote Login:.*On.*Service com.openssh.sshd is loaded"; then
    pass "Sudo Fail + Launchctl Success -> Detected ON"
else
    fail "Sudo Fail + Launchctl Success failed. Output:"
    echo "$OUTPUT"
fi

# Test 2: Sudo fails, Launchctl fails, Port succeeds (Service On via Port)
# ------------------------------------------------------------------------
MOCK_LAUNCHCTL_SSH="off"
MOCK_PORT_SSH="on"

OUTPUT=$(ssh_check_sshd_status)
if echo "$OUTPUT" | grep -q "Remote Login:.*On.*Listening on Port 22"; then
    pass "Launchctl Fail + Port Success -> Detected ON"
else
    fail "Launchctl Fail + Port Success failed. Output:"
    echo "$OUTPUT"
fi

# Test 3: All Fail (Service Off)
# ------------------------------
MOCK_LAUNCHCTL_SSH="off"
MOCK_PORT_SSH="off"

OUTPUT=$(ssh_check_sshd_status)
if echo "$OUTPUT" | grep -q "Remote Login:.*Off"; then
    pass "All Fail -> Detected OFF"
else
    fail "All Fail failed. Output:"
    echo "$OUTPUT"
fi

echo "--- suite done (cumulative passed=$PASSED failed=$FAILED) ---"

start_suite "SSH Key Audit"

# Test 1: No SSH directory
export HOME="/tmp/nonexistent_home_$$"
OUTPUT=$(ssh_audit_keys)
if echo "$OUTPUT" | grep -q "No SSH directory found"; then
    pass "Audit -> Handled missing .ssh directory"
else
    fail "Audit -> Failed to handle missing .ssh directory. Output:"
    echo "$OUTPUT"
fi

# Test 2: With keys
export HOME=$(mktemp -d)
mkdir -p "$HOME/.ssh"
touch "$HOME/.ssh/id_rsa"
touch "$HOME/.ssh/id_ed25519"
touch "$HOME/.ssh/id_rsa.pub" # Should be skipped

# Mock ssh-keygen
ssh-keygen() {
    # -y -P "" -f <key>
    # If the key is id_rsa, let's pretend it HAS NO passphrase (succeeds)
    # If the key is id_ed25519, let's pretend it HAS a passphrase (fails)
    if [[ "$*" == *id_rsa* ]]; then
        return 0 # No passphrase
    else
        return 1 # Has passphrase
    fi
}

OUTPUT=$(ssh_audit_keys)

if echo "$OUTPUT" | grep -q '\[RISK\] Key uses RSA'; then
    pass "Audit -> Detected RSA key risk"
else
    fail "Audit -> Failed to detect RSA key. Output:"
    echo "$OUTPUT"
fi

if echo "$OUTPUT" | grep -q '\[PASS\] Key uses strong encryption'; then
    pass "Audit -> Detected strong encryption"
else
    fail "Audit -> Failed to detect strong encryption. Output:"
    echo "$OUTPUT"
fi

if echo "$OUTPUT" | grep -q '\[RISK\] Key (id_rsa) does NOT have a passphrase'; then
    pass "Audit -> Detected missing passphrase"
else
    fail "Audit -> Failed to detect missing passphrase. Output:"
    echo "$OUTPUT"
fi

if echo "$OUTPUT" | grep -q '\[PASS\] Key (id_ed25519) requires a passphrase'; then
    pass "Audit -> Detected existing passphrase"
else
    fail "Audit -> Failed to detect existing passphrase. Output:"
    echo "$OUTPUT"
fi

if echo "$OUTPUT" | grep -q '1/2 keys are protected by a passphrase'; then
    pass "Audit -> Correct summary counts"
else
    fail "Audit -> Incorrect summary counts. Output:"
    echo "$OUTPUT"
fi

rm -rf "$HOME"
echo "--- suite done (cumulative passed=$PASSED failed=$FAILED) ---"

start_suite "SSHD hardening render/validate/rollback (finding 15)"

# Hermetic: temp target/hostkey dir, fake sshd, mocked sudo layer.
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export ROOT_DIR
ask_confirmation() { return 0; }
start_sudo_keepalive() { :; }
execute_sudo() { shift; "$@"; }
source "$ROOT_DIR/lib/ssh.sh"

SSHD_T="$(mktemp -d)"
mkdir -p "$SSHD_T/keys"
touch "$SSHD_T/keys/ssh_host_ed25519_key"
echo "original-config" > "$SSHD_T/sshd_config"
# Fake sshd: staged validation passes, installed validation fails,
# so the original config must be auto-restored.
cat > "$SSHD_T/fake-sshd" <<FAKE
#!/bin/sh
case "\$3" in
  "$SSHD_T/sshd_config") exit 1 ;;
  *) exit 0 ;;
esac
FAKE
chmod +x "$SSHD_T/fake-sshd"

if BA_SSHD_CONFIG_TARGET="$SSHD_T/sshd_config" \
   BA_SSHD_HOSTKEY_DIR="$SSHD_T/keys" \
   BA_SSHD_BIN="$SSHD_T/fake-sshd" \
   SUDO_USER="alice" ssh_harden_sshd >/dev/null 2>&1; then
    fail "harden-sshd should fail when installed config is invalid"
else
    pass "harden-sshd fails when installed config is invalid"
fi
if [ "$(cat "$SSHD_T/sshd_config")" = "original-config" ]; then
    pass "Original sshd_config auto-restored on validation failure"
else
    fail "Original sshd_config not restored: $(cat "$SSHD_T/sshd_config")"
fi

# No host keys: refuse before touching the target.
mkdir -p "$SSHD_T/empty-keys"
if BA_SSHD_CONFIG_TARGET="$SSHD_T/sshd_config" \
   BA_SSHD_HOSTKEY_DIR="$SSHD_T/empty-keys" \
   BA_SSHD_BIN="$SSHD_T/fake-sshd" \
   SUDO_USER="alice" ssh_harden_sshd >/dev/null 2>&1; then
    fail "harden-sshd should refuse when no host keys exist"
else
    pass "harden-sshd refuses when no host keys exist"
fi
if [ "$(cat "$SSHD_T/sshd_config")" = "original-config" ]; then
    pass "Target untouched when no host keys exist"
else
    fail "Target modified despite missing host keys"
fi

# Unsafe username: refuse to render.
if ssh_render_sshd_config "$ROOT_DIR/config/ssh/sshd_config" \
       "$SSHD_T/rendered" 'alice; rm -rf /' "$SSHD_T/keys" 2>/dev/null; then
    fail "Render should refuse unsafe AllowUsers value"
else
    pass "Render refuses unsafe AllowUsers value"
fi

rm -rf "$SSHD_T"
end_suite
