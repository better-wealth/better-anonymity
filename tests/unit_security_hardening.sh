#!/bin/bash
# tests/unit_security_hardening.sh
# Regression tests for security issue #9. Everything is mocked: no real
# sudo, no host mutation, state under a temp HOME.

source "$(dirname "$0")/test_framework.sh"

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
export ROOT_DIR
TEST_HOME="$(mktemp -d)"
export HOME="$TEST_HOME"
export TMPDIR="$TEST_HOME/tmp"
mkdir -p "$TMPDIR"

get_airport_bin() { echo ""; }
source "$ROOT_DIR/lib/core.sh"
source "$ROOT_DIR/lib/firewall.sh"
source "$ROOT_DIR/lib/network.sh"
source "$ROOT_DIR/lib/vault.sh"
source "$ROOT_DIR/lib/cleanup.sh"
source "$ROOT_DIR/lib/captive.sh"
source "$ROOT_DIR/lib/i2p_manager.sh"
source "$ROOT_DIR/lib/macos_hardening.sh"
source "$ROOT_DIR/lib/installers.sh"
source "$ROOT_DIR/lib/wifi.sh"

info() { echo "INFO: $*"; }
warn() { echo "WARN: $*"; }
error() { echo "ERROR: $*"; }
success() { echo "SUCCESS: $*"; }
execute_sudo() { echo "SUDO_EXEC: $*"; return 0; }
sudo() { echo "SUDO: $*"; return 0; }
CONFIRM_ANSWER=1
ask_confirmation() { return "$CONFIRM_ANSWER"; }

start_suite "Security #9 hardening"

# --- PF blocklist validation ---
PF_OUT=$(printf '%s\n' \
    '8.8.8.8' '1.2.3.0/24' '192.168.1.1' '172.20.0.1' '100.64.0.1' \
    '999.1.1.1' '1.2.3.4/0' '01.2.3.4' 'evil.example.com' \
    '5.6.7.8; block drop in all' '# comment' '224.0.0.1' \
    | filter_pf_blocklist)
assert_contains "$PF_OUT" "8.8.8.8" "PF: valid IP kept"
assert_contains "$PF_OUT" "1.2.3.0/24" "PF: valid CIDR kept"
for bad in 192.168.1.1 172.20.0.1 100.64.0.1 999.1.1.1 01.2.3.4 evil 224.0.0.1; do
    if [[ "$PF_OUT" == *"$bad"* ]]; then fail "PF: rejected $bad"; else pass "PF: rejected $bad"; fi
done
if [[ "$PF_OUT" == *"/0"* ]]; then fail "PF: rejected /0"; else pass "PF: rejected /0"; fi

# PF deploy uses mktemp, not predictable /tmp paths
curl() { printf '%s\n' '8.8.8.8' '192.168.1.1' '9.9.9.9/32'; }
save_state_var() { echo "STATE: $*"; }
OUTPUT=$(firewall_enable_blocklist 2>&1)
assert_contains "$OUTPUT" "2 unique threat IPs" "PF: only validated IPs deployed"
assert_contains "$OUTPUT" "install -m 644 -o root -g wheel" "PF: blocklist installed root-owned"
if [[ "$OUTPUT" == *"/tmp/pf-"* ]]; then fail "PF: no predictable /tmp path"; else pass "PF: no predictable /tmp path"; fi
unset -f curl save_state_var

# --- Hosts blocklist validation ---
HOSTS_OUT=$(printf '%s\n' \
    '0.0.0.0 ads.example.com' '127.0.0.1 tracker.example.net # c' \
    '203.0.113.9 bank.example.com' '0.0.0.0 not a host' \
    | filter_hosts_blocklist)
assert_contains "$HOSTS_OUT" "0.0.0.0 ads.example.com" "Hosts: sinkhole kept"
if [[ "$HOSTS_OUT" == *"bank.example.com"* ]]; then fail "Hosts: attacker mapping dropped"; else pass "Hosts: attacker mapping dropped"; fi

# --- Vault traversal ---
for bad in '../escape' 'a/b' '..' '-rf' '.hidden' 'a..b'; do
    if vault_validate_name "$bad" 2>/dev/null; then fail "Vault: rejected '$bad'"; else pass "Vault: rejected '$bad'"; fi
done
if vault_validate_name 'ok-name_1.2' 2>/dev/null; then pass "Vault: normal name accepted"; else fail "Vault: normal name accepted"; fi
gpg() { echo "GPG: $*"; return 0; }
CONFIRM_ANSWER=0
OUTPUT=$(vault_write '../../escape' 2>&1); rc=$?
if [ "$rc" -ne 0 ] && [[ "$OUTPUT" != *"GPG:"* ]]; then pass "Vault: traversal write blocked before gpg"; else fail "Vault: traversal write blocked before gpg"; fi
unset -f gpg

# --- Shell / Python / AppleScript injection ---
if check_port '127.0.0.1;id' 53 1; then fail "check_port: host injection rejected"; else pass "check_port: host injection rejected"; fi
if check_port '127.0.0.1' '53;id' 1; then fail "check_port: port injection rejected"; else pass "check_port: port injection rejected"; fi

mkdir -p "$TEST_HOME/config"
printf '{"hardening":{"enable_firewall":false}}' > "$TEST_HOME/config/settings.json"
CONFIG_DIR="$TEST_HOME/config"
assert_equals "false" "$(config_get hardening enable_firewall true)" "config_get: normal lookup"
assert_equals "true" "$(config_get "x');import os;os.system('id');#" y true)" "config_get: injection falls back to default"

osascript() { echo "argc=$# arg7=$7 arg8=$8"; }
unset SUDO_USER
OUTPUT=$(notify_user 'Ti"tle' 'msg"; do shell script "id')
assert_contains "$OUTPUT" 'arg7=Ti"tle' "AppleScript: title passed as argv"
assert_contains "$OUTPUT" 'arg8=msg"; do shell script "id' "AppleScript: msg passed as argv"
unset -f osascript

# --- Quarantine: no blanket Downloads strip; single-file needs consent ---
mkdir -p "$HOME/Library/Preferences" "$HOME/Downloads"
touch "$HOME/Library/Preferences/com.apple.LaunchServices.QuarantineEventsV2"
sqlite3() { echo "SQL: $*"; return 0; }
find() { echo "FIND_CALL: $*"; }
xattr() { echo "XATTR_CALL: $*"; }
OUTPUT=$(cleanup_quarantine 2>&1)
if [[ "$OUTPUT" == *"FIND_CALL"* || "$OUTPUT" == *"XATTR_CALL"* ]]; then
    fail "Quarantine: Downloads attrs untouched"
else
    pass "Quarantine: Downloads attrs untouched"
fi
touch "$HOME/Downloads/file.dmg"
CONFIRM_ANSWER=1
OUTPUT=$(remove_file_metadata "$HOME/Downloads/file.dmg" 2>&1)
if [[ "$OUTPUT" == *"XATTR_CALL"* ]]; then fail "Quarantine: decline (default No) strips nothing"; else pass "Quarantine: decline (default No) strips nothing"; fi
CONFIRM_ANSWER=0
OUTPUT=$(remove_file_metadata "$HOME/Downloads/file.dmg" 2>&1)
assert_contains "$OUTPUT" "XATTR_CALL: -d com.apple.quarantine" "Quarantine: explicit file + consent strips"
unset -f sqlite3 find xattr

# --- Sudoers: visudo gate ---
sudo() { return 0; }
visudo() { echo "VISUDO: $*"; return 0; }
OUTPUT=$(hardening_secure_sudoers 2>&1)
assert_contains "$OUTPUT" "VISUDO: -cf" "Sudoers: validated with visudo"
assert_contains "$OUTPUT" "install -m 0440 -o root -g wheel" "Sudoers: installed 0440 root-owned"
visudo() { echo "VISUDO: $*"; return 1; }
OUTPUT=$(hardening_secure_sudoers 2>&1)
if [[ "$OUTPUT" == *"SUDO_EXEC: Set Sudo Timeout"* ]]; then fail "Sudoers: visudo failure blocks install"; else pass "Sudoers: visudo failure blocks install"; fi
unset -f visudo

# --- Privoxy: URL logging stripped from deployed config ---
PRIVOXY_ROOT="$TEST_HOME/privoxy-root"
mkdir -p "$PRIVOXY_ROOT/config/privoxy" "$TEST_HOME/brew/etc/privoxy"
cat > "$PRIVOXY_ROOT/config/privoxy/config" <<'EOF'
logdir /usr/local/var/log/privoxy
logfile logfile
debug     1 # Log the destination for each request
debug  1024 # blocked destinations
debug  4096 # Startup banner
listen-address 127.0.0.1:8118
EOF
require_brew() { :; }
install_brew_package() { :; }
brew() { echo "started privoxy"; }
networksetup() { echo "Enabled: Yes"; }
pgrep() { return 0; }
check_config_and_backup() { echo "DEPLOYED_CONFIG_BEGIN"; cat "$1"; echo "DEPLOYED_CONFIG_END"; return 0; }
SAVED_ROOT="$ROOT_DIR"; ROOT_DIR="$PRIVOXY_ROOT"
BREW_PREFIX="$TEST_HOME/brew"; PLATFORM_ARCH="arm64"; PLATFORM_WIFI_SERVICE="Wi-Fi"
OUTPUT=$(install_privoxy 2>&1)
ROOT_DIR="$SAVED_ROOT"
if [[ "$OUTPUT" == *"logfile logfile"* ]]; then fail "Privoxy: logfile stripped"; else pass "Privoxy: logfile stripped"; fi
if [[ "$OUTPUT" == *"debug     1"* || "$OUTPUT" == *"debug  1024"* ]]; then fail "Privoxy: URL debug levels stripped"; else pass "Privoxy: URL debug levels stripped"; fi
assert_contains "$OUTPUT" "debug  4096" "Privoxy: banner debug kept"
unset -f require_brew install_brew_package brew networksetup pgrep check_config_and_backup

# --- LaunchDaemon: consent + root-owned copy, never user CLI ---
CONFIRM_ANSWER=1
OUTPUT=$(wifi_install_spoof_daemon 2>&1)
if [[ "$OUTPUT" == *"launchctl load"* ]]; then fail "Daemon: decline installs nothing"; else pass "Daemon: decline installs nothing"; fi
CONFIRM_ANSWER=0
OUTPUT=$(wifi_install_spoof_daemon 2>&1)
assert_contains "$OUTPUT" "chown -R root:wheel /Library/Application Support/BetterAnonymity" "Daemon: root-owned copy"
assert_contains "$OUTPUT" "install -m 644 -o root -g wheel" "Daemon: plist installed root-owned"
assert_contains "$OUTPUT" "launchctl load /Library/LaunchDaemons/com.better-anonymity.macspoof.plist" "Daemon: loaded after install"

# --- I2P pidfile: private location + forged PID not killed ---
case "$I2P_PID_FILE" in
    "$HOME"/*) pass "I2P: pidfile under private HOME state dir" ;;
    *) fail "I2P: pidfile under private HOME state dir (got $I2P_PID_FILE)" ;;
esac
mkdir -p "$(dirname "$I2P_PID_FILE")"
echo "4242" > "$I2P_PID_FILE"
ps() { echo "/usr/bin/sleep 1000"; }
kill() { echo "KILL_CALL: $*"; return 0; }
i2prouter() { return 1; }
pgrep() { return 1; }
OUTPUT=$(i2p_stop 2>&1)
if [[ "$OUTPUT" == *"KILL_CALL: 4242"* ]]; then fail "I2P: forged pidfile PID not killed"; else pass "I2P: forged pidfile PID not killed"; fi
unset -f ps kill i2prouter pgrep

# --- Static checks: no deferred root script / curl|bash left in lib/ ---
if grep -rq 'deferred_sudo_script=$(mktemp)' "$ROOT_DIR/lib/"; then fail "Static: no deferred sudo script"; else pass "Static: no deferred sudo script"; fi
if grep -rEq 'curl[^|]*\|[[:space:]]*(ba)?sh|bash -c "\$\(curl' "$ROOT_DIR/lib/"; then fail "Static: no curl|bash"; else pass "Static: no curl|bash"; fi
if grep -rq 'find "$HOME/Downloads" -type f -exec xattr' "$ROOT_DIR/lib/"; then fail "Static: no Downloads quarantine strip"; else pass "Static: no Downloads quarantine strip"; fi

rm -rf "$TEST_HOME"
end_suite
