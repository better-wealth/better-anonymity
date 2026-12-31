#!/bin/bash

# tests/test_framework.sh
# Minimal bash testing framework

# Export TERM to prevent "TERM environment variable not set" errors in CI
export TERM="${TERM:-xterm-256color}"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
NC='\033[0m'

PASSED=0
FAILED=0

start_suite() {
    echo "Running Test Suite: $1"
    echo "----------------------------------------"
}

end_suite() {
    echo "----------------------------------------"
    echo "Tests Completed."
    echo -e "Passed: ${GREEN}$PASSED${NC}"
    echo -e "Failed: ${RED}$FAILED${NC}"
    
    if [ $FAILED -gt 0 ]; then
        exit 1
    else
        exit 0
    fi
}

assert_equals() {
    local expected="$1"
    local actual="$2"
    local message="$3"

    if [ "$expected" == "$actual" ]; then
        echo -e "${GREEN}[PASS]${NC} $message"
        ((PASSED++))
    else
        echo -e "${RED}[FAIL]${NC} $message"
        echo "       Expected: '$expected'"
        echo "       Actual:   '$actual'"
        ((FAILED++))
    fi
}

assert_contains() {
    local haystack="$1"
    local needle="$2"
    local message="$3"

    if [[ "$haystack" == *"$needle"* ]]; then
        echo -e "${GREEN}[PASS]${NC} $message"
        ((PASSED++))
    else
        echo -e "${RED}[FAIL]${NC} $message"
        echo "       Could not find '$needle' in output"
        echo "       ACTUAL: $haystack"
        ((FAILED++))
    fi
}

assert_match() {
    local haystack="$1"
    local regex="$2"
    local message="$3"

    if [[ "$haystack" =~ $regex ]]; then
        echo -e "${GREEN}[PASS]${NC} $message"
        ((PASSED++))
    else
        echo -e "${RED}[FAIL]${NC} $message"
        echo "       Regex '$regex' did not match output"
        echo "       ACTUAL: $haystack"
        ((FAILED++))
    fi
}

assert_file_exists() {
    local file="$1"
    local message="${2:-File should exist: $file}"
    
    if [ -f "$file" ]; then
        echo -e "${GREEN}[PASS]${NC} $message"
        ((PASSED++))
    else
        echo -e "${RED}[FAIL]${NC} $message"
        echo "       File not found: $file"
        ((FAILED++))
    fi
}


pass() {
    echo -e "${GREEN}[PASS]${NC} $1"
    ((PASSED++))
}

fail() {
    echo -e "${RED}[FAIL]${NC} $1"
    ((FAILED++))
}

# ========================================
# Global Test Mocks (No User Interaction)
# ========================================

# Safe sudo mock: NEVER executes the wrapped command, so a test can
# never mutate the host (the previous mock passed "$@" through and ran
# it unprivileged, which could still modify user-writable state).
# Invocations are recorded for assertions: set SUDO_MOCK_LOG to a file
# path to append one "sudo <args>" line per call.
sudo() {
    if [ -n "${SUDO_MOCK_LOG:-}" ]; then
        printf 'sudo %s\n' "$*" >> "$SUDO_MOCK_LOG"
    fi
    echo "[mock sudo] $*" >&2
    return 0
}
export -f sudo
