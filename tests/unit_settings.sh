#!/bin/bash

# tests/unit_settings.sh
# Unit tests for settings idempotency (hardening, network, ssh)

source "$(dirname "$0")/test_framework.sh"

# Helper functions
pass() {
    echo -e "${GREEN}[PASS]${NC} $1"
    ((PASSED++))
}

fail() {
    echo -e "${RED}[FAIL]${NC} $1"
    ((FAILED++))
}

# Mock ROOT_DIR
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
export ROOT_DIR

# Mock sudo keepalive BEFORE sourcing lib/core.sh to prevent password prompts
start_sudo_keepalive() { :; }
stop_sudo_keepalive() { :; }

source "$(dirname "$0")/../lib/core.sh"
source "$(dirname "$0")/../lib/macos_hardening.sh"
source "$(dirname "$0")/../lib/network.sh"
source "$(dirname "$0")/../lib/ssh.sh"

start_suite "Settings Idempotency"

# Test 1: MacOS Hardening Checks
# ------------------------------
# Mock defaults
DEFAULTS_WRITE_CALLED=0

# Mock ask_confirmation to always say yes
ask_confirmation() { return 0; }


defaults() {
    local op=$1
    local domain=$2
    local key=$3
    
    if [ "$op" == "read" ]; then
        # Return correct expected values to simulate "Already Set" state
        if [[ "$domain" == *"Keystone.Agent"* ]]; then echo "0"; fi
        if [[ "$domain" == *"autoupdate2"* ]]; then echo "Manual"; fi
        if [[ "$domain" == *"office.telemetry"* ]]; then 
             if [[ "$key" == "ZeroDiagnosticData" ]]; then
                 echo "1"
             else
                 echo "0"
             fi
        elif [[ "$domain" == *"com.microsoft.office"* ]] && [[ "$key" == "DiagnosticDataTypePreference" ]]; then
             echo "ZeroDiagnosticData"
        fi
        return 0
    elif [ "$op" == "write" ]; then
        DEFAULTS_WRITE_CALLED=1
        echo "Written ($domain $key)"
    fi
}

# Scenario: Defaults already set correctly
DEFAULTS_WRITE_CALLED=0
hardening_disable_app_telemetry
if [ "$DEFAULTS_WRITE_CALLED" -eq 0 ]; then
    pass "Should NOT write defaults if already set"
else
    fail "Should NOT write defaults if already set"
fi

# Scenario: Defaults incorrect
# Redefine mock to return garbage
defaults() {
    local op=$1
    if [ "$op" == "read" ]; then
        echo "WRONG_VALUE"
        return 0
    elif [ "$op" == "write" ]; then
        DEFAULTS_WRITE_CALLED=1
    fi
}
DEFAULTS_WRITE_CALLED=0
hardening_disable_app_telemetry
if [ "$DEFAULTS_WRITE_CALLED" -eq 1 ]; then
    pass "Should write defaults if incorrect"
else
    fail "Should write defaults if incorrect"
fi


# Test 2: Network DNS Checks
# --------------------------
NETWORKSETUP_GET_RET=""
EXECUTE_SUDO_CALLED=0

# Mock networksetup
networksetup() {
    if [ "$1" == "-listallnetworkservices" ]; then
        echo "Wi-Fi"
    elif [ "$1" == "-getdnsservers" ]; then
        echo "$NETWORKSETUP_GET_RET"
    elif [ "$1" == "-setdnsservers" ]; then
        return 0
    fi
}
# Mock execute_sudo to track calls
execute_sudo() {
    local desc="$1"
    if [[ "$desc" == "Set DNS"* ]]; then
        echo "1" > /tmp/execute_sudo_called
    fi
}

# Scenario: DNS already matches
NETWORKSETUP_GET_RET="9.9.9.9
149.112.112.112"
rm -f /tmp/execute_sudo_called
network_set_dns "quad9"
if [ ! -f /tmp/execute_sudo_called ]; then
    pass "Should NOT set DNS if already matches"
else
    fail "Should NOT set DNS if already matches"
fi

# Scenario: DNS differs
NETWORKSETUP_GET_RET="1.1.1.1" # Cloudflare
rm -f /tmp/execute_sudo_called
network_set_dns "quad9"
if [ -f /tmp/execute_sudo_called ]; then
    pass "Should set DNS if differs"
else
    fail "Should set DNS if differs"
fi


# Test 3: SSH hardening validates staged config before install
# (finding 15; replaces the old check_config_and_backup flow test)
SSHD_T="$(mktemp -d)"
mkdir -p "$SSHD_T/keys"
touch "$SSHD_T/keys/ssh_host_ed25519_key"
echo "original" > "$SSHD_T/sshd_config"
printf '#!/bin/sh\nexit 0\n' > "$SSHD_T/fake-sshd"
chmod +x "$SSHD_T/fake-sshd"
VALIDATE_CALLS=""
execute_sudo() {
    VALIDATE_CALLS="$VALIDATE_CALLS $1"
    shift
    "$@"
}
ask_confirmation() { return 0; }
start_sudo_keepalive() { return 0; }
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export ROOT_DIR
source "$ROOT_DIR/lib/ssh.sh"

BA_SSHD_CONFIG_TARGET="$SSHD_T/sshd_config" \
BA_SSHD_HOSTKEY_DIR="$SSHD_T/keys" \
BA_SSHD_BIN="$SSHD_T/fake-sshd" \
SUDO_USER="alice" ssh_harden_sshd >/dev/null 2>&1
case "$VALIDATE_CALLS" in
    *"Validate staged sshd_config"*"Validate installed sshd_config"*)
        pass "Staged config validated before install, installed config validated after" ;;
    *)
        fail "Should validate staged then installed config (calls:$VALIDATE_CALLS)" ;;
esac
if grep -q "^AllowUsers alice$" "$SSHD_T/sshd_config"; then
    pass "AllowUsers rendered to invoking user"
else
    fail "AllowUsers should be the invoking user"
fi
rm -rf "$SSHD_T"

end_suite

