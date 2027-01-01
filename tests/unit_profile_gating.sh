#!/bin/bash

# tests/unit_profile_gating.sh
# Finding 5 regression: setup/auto and the menu Misc Hardening path
# must honor the balanced safer defaults / profile gating, not run
# secure_sudoers, anonymize_hostname, remove_guest, ensure_lockdown
# or TCC reset unconditionally. Fully mocked: no hardening function
# here touches the host.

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
clear() { :; }
show_banner() { :; }
load_module() { :; }
start_sudo_keepalive() { :; }

# Record every hardening step the wizard/menu actually invokes.
CALLS=""
for fn in hardening_enable_firewall hardening_secure_sudoers \
          hardening_set_umask hardening_disable_bonjour \
          hardening_disable_analytics hardening_update_system \
          hardening_configure_privacy hardening_secure_screen \
          hardening_harden_finder hardening_anonymize_hostname \
          hardening_secure_homebrew hardening_disable_captive_portal \
          hardening_remove_guest hardening_reset_tcc \
          hardening_ensure_filevault hardening_ensure_lockdown \
          hardening_privacy_tweaks; do
    eval "$fn() { CALLS=\"\$CALLS $fn\"; }"
done

# Yes to the first two prompts (basic + run-all), no to everything
# after (DNS, PingBar, hosts, browser, tools, cleanup).
PROMPT_COUNT=0
ask_confirmation() {
    PROMPT_COUNT=$((PROMPT_COUNT + 1))
    [ "$PROMPT_COUNT" -le 2 ]
}
ask_confirmation_with_info() { ask_confirmation "$1"; }

source "$ROOT_DIR/lib/profiles.sh"
source "$ROOT_DIR/lib/lifecycle.sh"
source "$ROOT_DIR/lib/menus.sh"
# State capture is covered elsewhere; keep this suite hermetic.
lifecycle_capture_state() { :; }

run_setup() {
    CALLS=""
    PROMPT_COUNT=0
    BA_PROFILE="$1"
    BA_PROFILE_SOURCE="test"
    export BA_PROFILE BA_PROFILE_SOURCE
    lifecycle_setup >/dev/null 2>&1
}

start_suite "Profile gating: setup wizard"

run_setup balanced
for forbidden in hardening_secure_sudoers hardening_anonymize_hostname \
                 hardening_remove_guest hardening_ensure_lockdown \
                 hardening_reset_tcc; do
    case " $CALLS " in
        *" $forbidden "*)
            fail "balanced setup must not run $forbidden (calls:$CALLS)" ;;
        *)
            pass "balanced setup skips $forbidden" ;;
    esac
done
case " $CALLS " in
    *" hardening_enable_firewall "*) pass "balanced setup still runs enabled steps" ;;
    *) fail "balanced setup should run hardening_enable_firewall (calls:$CALLS)" ;;
esac

run_setup aggressive
for expected in hardening_secure_sudoers hardening_anonymize_hostname \
                hardening_remove_guest hardening_reset_tcc; do
    case " $CALLS " in
        *" $expected "*) pass "aggressive setup runs $expected (explicit opt-in)" ;;
        *) fail "aggressive setup should run $expected (calls:$CALLS)" ;;
    esac
done
case " $CALLS " in
    *" hardening_ensure_lockdown "*) fail "aggressive setup must not run Lockdown Mode" ;;
    *) pass "aggressive setup skips Lockdown Mode" ;;
esac

run_setup lockdown
case " $CALLS " in
    *" hardening_ensure_lockdown "*) pass "lockdown setup runs ensure_lockdown (explicit opt-in)" ;;
    *) fail "lockdown setup should run hardening_ensure_lockdown (calls:$CALLS)" ;;
esac

start_suite "Profile gating: menu Misc Hardening"

run_menu_misc() {
    CALLS=""
    BA_PROFILE="$1"
    export BA_PROFILE
    menu_hardening >/dev/null 2>&1 <<EOF
4

b
EOF
}

run_menu_misc balanced
for forbidden in hardening_secure_sudoers hardening_remove_guest \
                 hardening_privacy_tweaks hardening_reset_tcc; do
    case " $CALLS " in
        *" $forbidden "*)
            fail "balanced menu Misc must not run $forbidden (calls:$CALLS)" ;;
        *)
            pass "balanced menu Misc skips $forbidden" ;;
    esac
done

run_menu_misc aggressive
for expected in hardening_secure_sudoers hardening_remove_guest \
                hardening_reset_tcc; do
    case " $CALLS " in
        *" $expected "*) pass "aggressive menu Misc runs $expected" ;;
        *) fail "aggressive menu Misc should run $expected (calls:$CALLS)" ;;
    esac
done

end_suite
