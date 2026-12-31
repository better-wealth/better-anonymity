#!/bin/bash

# lib/audit.sh
# Unified audit/report command: consolidates the concepts behind
# `diagnose` (lib/diagnosis.sh), `verify-security`
# (lib/macos_hardening.sh hardening_verify) and `verify-dns`
# (lib/network.sh network_verify_anonymity) into one scored report with
# per-check remediation hints and text / Markdown / JSON export.
#
# Safety properties:
#   * Read-only. Every check only queries state (defaults read,
#     networksetup -get*, socketfilterfw --get*, fdesetup status, ...).
#     Nothing is changed, no sudo is requested, and remediation hints
#     are advice only -- audit never applies them.
#   * The only network traffic is the optional DNSSEC probe, and only
#     when --dnssec is passed explicitly.
#   * Checks whose tools are unavailable (e.g. auditing on Linux, or a
#     missing brew) report "skip" and are excluded from the score
#     instead of failing.
#   * The legacy diagnose / verify-security / verify-dns commands keep
#     working unchanged; audit is the consolidated view.
#
# Scoring: each check has a weight. pass = full weight, warn = half,
# fail = 0, skip = excluded. Score is earned/possible as a percentage,
# overall and per category (security / dns / tools).
#
# Usage: audit_run [--format text|markdown|json] [--output PATH] [--dnssec]
# Exit status: 0 = report produced (regardless of score), 2 = bad usage.
#
# This file only defines functions; sourcing it changes nothing.

_AUDIT_RECORDS_FILE=""

# audit_record <category> <id> <title> <status> <weight> <detail> <remediation>
audit_record() {
    local category="$1" id="$2" title="$3" status="$4" weight="$5"
    local detail="$6" remediation="$7"
    # TSV storage: strip tabs/newlines from free-text fields.
    detail="$(printf '%s' "$detail" | tr '\t\n\r' '   ')"
    remediation="$(printf '%s' "$remediation" | tr '\t\n\r' '   ')"
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
        "$category" "$id" "$title" "$status" "$weight" "$detail" "$remediation" \
        >> "$_AUDIT_RECORDS_FILE"
}

_audit_skip() {
    # _audit_skip <category> <id> <title> <weight> <reason>
    audit_record "$1" "$2" "$3" "skip" "$4" "$5" "Re-run on macOS with the required tool available."
}

_audit_have() {
    command -v "$1" >/dev/null 2>&1
}

# --- Security checks (verify-security + diagnosis) ---------------------

_audit_check_firewall() {
    local cmd="${SOCKETFILTERFW_CMD:-/usr/libexec/ApplicationFirewall/socketfilterfw}"
    if [ ! -x "$cmd" ] && ! _audit_have "$cmd"; then
        _audit_skip security firewall "Application Firewall enabled" 15 "socketfilterfw not available"
        _audit_skip security firewall_stealth "Firewall stealth mode" 5 "socketfilterfw not available"
        return
    fi
    if "$cmd" --getglobalstate 2>/dev/null | grep -E -q "enabled|on"; then
        audit_record security firewall "Application Firewall enabled" pass 15 \
            "Firewall is enabled." "None."
    else
        audit_record security firewall "Application Firewall enabled" fail 15 \
            "Firewall is disabled." \
            "Run 'better-anonymity --dry-run harden' to preview, then 'better-anonymity harden' (enable_firewall)."
    fi
    if "$cmd" --getstealthmode 2>/dev/null | grep -E -q "enabled|on"; then
        audit_record security firewall_stealth "Firewall stealth mode" pass 5 \
            "Stealth mode is enabled." "None."
    else
        audit_record security firewall_stealth "Firewall stealth mode" fail 5 \
            "Stealth mode is disabled." \
            "Enable via 'better-anonymity harden' (enable_firewall) or System Settings > Network > Firewall."
    fi
}

_audit_check_filevault_sip_gatekeeper() {
    if _audit_have fdesetup; then
        if fdesetup status 2>/dev/null | grep -q "FileVault is On"; then
            audit_record security filevault "FileVault disk encryption" pass 15 \
                "FileVault is on." "None."
        else
            audit_record security filevault "FileVault disk encryption" fail 15 \
                "FileVault is off." \
                "Enable FileVault in System Settings > Privacy & Security, or via 'better-anonymity harden' (ensure_filevault)."
        fi
    else
        _audit_skip security filevault "FileVault disk encryption" 15 "fdesetup not available"
    fi

    if _audit_have csrutil; then
        if csrutil status 2>/dev/null | grep -q "enabled"; then
            audit_record security sip "System Integrity Protection (SIP)" pass 15 \
                "SIP is enabled." "None."
        else
            audit_record security sip "System Integrity Protection (SIP)" fail 15 \
                "SIP is disabled." \
                "Re-enable SIP from Recovery Mode (csrutil enable); do not run with SIP off."
        fi
    else
        _audit_skip security sip "System Integrity Protection (SIP)" 15 "csrutil not available"
    fi

    if _audit_have spctl; then
        if spctl --status 2>/dev/null | grep -q "assessments enabled"; then
            audit_record security gatekeeper "Gatekeeper assessments" pass 15 \
                "Gatekeeper assessments are enabled." "None."
        else
            audit_record security gatekeeper "Gatekeeper assessments" fail 15 \
                "Gatekeeper assessments are disabled." \
                "Re-enable with 'sudo spctl --master-enable' or System Settings > Privacy & Security."
        fi
    else
        _audit_skip security gatekeeper "Gatekeeper assessments" 15 "spctl not available"
    fi
}

_audit_defaults_read() {
    # Echo value, return non-zero when unset/unreadable.
    defaults read "$1" "$2" 2>/dev/null
}

_audit_check_defaults_based() {
    if ! _audit_have defaults; then
        _audit_skip security lockdown_mode "Lockdown Mode" 5 "defaults not available"
        _audit_skip security auto_login "Automatic login disabled" 5 "defaults not available"
        _audit_skip security screensaver "Screen saver locks promptly" 5 "defaults not available"
        _audit_skip security terminal_secure_keyboard "Terminal Secure Keyboard Entry" 5 "defaults not available"
        _audit_skip security analytics "Apple analytics submission disabled" 10 "defaults not available"
        _audit_skip security ad_tracking "Ad tracking limited" 5 "defaults not available"
        _audit_skip security auto_updates "Automatic update checks" 5 "defaults not available"
        return
    fi

    local value
    value="$(_audit_defaults_read .GlobalPreferences.plist LDMStatus)" || value=""
    if [ "$value" = "1" ]; then
        audit_record security lockdown_mode "Lockdown Mode" pass 5 \
            "Lockdown Mode is enabled." "None."
    elif [ "$value" = "0" ]; then
        audit_record security lockdown_mode "Lockdown Mode" warn 5 \
            "Lockdown Mode is off (expected unless using the lockdown profile)." \
            "Optional: 'better-anonymity --profile lockdown --dry-run harden' previews enabling it; it restricts many features."
    else
        _audit_skip security lockdown_mode "Lockdown Mode" 5 "LDMStatus not readable (pre-Ventura or unset)"
    fi

    value="$(_audit_defaults_read /Library/Preferences/com.apple.loginwindow autoLoginUser)" || value=""
    if [ -n "$value" ]; then
        audit_record security auto_login "Automatic login disabled" fail 5 \
            "Automatic login is enabled for a user." \
            "Disable automatic login in System Settings > Users & Groups."
    else
        audit_record security auto_login "Automatic login disabled" pass 5 \
            "Automatic login is not configured." "None."
    fi

    value="$(defaults -currentHost read com.apple.screensaver idleTime 2>/dev/null)" || value=""
    case "$value" in
        ''|*[!0-9]*)
            audit_record security screensaver "Screen saver locks promptly" warn 5 \
                "Screen saver idle time is unset." \
                "Set a screen saver / lock delay of 20 minutes or less ('better-anonymity harden', secure_screen)."
            ;;
        0)
            audit_record security screensaver "Screen saver locks promptly" fail 5 \
                "Screen saver never triggers (idleTime=0)." \
                "Set a screen saver / lock delay of 20 minutes or less ('better-anonymity harden', secure_screen)."
            ;;
        *)
            if [ "$value" -le 1200 ]; then
                audit_record security screensaver "Screen saver locks promptly" pass 5 \
                    "Screen saver triggers after ${value}s." "None."
            else
                audit_record security screensaver "Screen saver locks promptly" warn 5 \
                    "Screen saver triggers after ${value}s (>20 minutes)." \
                    "Shorten to 20 minutes or less ('better-anonymity harden', secure_screen)."
            fi
            ;;
    esac

    value="$(_audit_defaults_read com.apple.Terminal SecureKeyboardEntry)" || value=""
    if [ "$value" = "1" ]; then
        audit_record security terminal_secure_keyboard "Terminal Secure Keyboard Entry" pass 5 \
            "Secure Keyboard Entry is enabled." "None."
    else
        audit_record security terminal_secure_keyboard "Terminal Secure Keyboard Entry" fail 5 \
            "Secure Keyboard Entry is disabled." \
            "Enable in Terminal > Secure Keyboard Entry, or via 'better-anonymity harden' (secure_terminals)."
    fi

    value="$(_audit_defaults_read /Library/Preferences/com.apple.loginwindow AutoSubmit)" || value=""
    if [ "$value" = "0" ]; then
        audit_record security analytics "Apple analytics submission disabled" pass 10 \
            "Analytics AutoSubmit is off." "None."
    else
        audit_record security analytics "Apple analytics submission disabled" fail 10 \
            "Analytics AutoSubmit is not off." \
            "Disable via 'better-anonymity harden' (disable_analytics) or System Settings > Privacy & Security > Analytics."
    fi

    value="$(_audit_defaults_read com.apple.AdLib forceLimitAdTracking)" || value=""
    if [ "$value" = "1" ]; then
        audit_record security ad_tracking "Ad tracking limited" pass 5 \
            "forceLimitAdTracking is on." "None."
    else
        audit_record security ad_tracking "Ad tracking limited" fail 5 \
            "Ad tracking is not limited." \
            "Limit ad tracking via 'better-anonymity harden' (configure_privacy) or System Settings > Privacy & Security > Apple Advertising."
    fi

    local check_enabled auto_update
    check_enabled="$(_audit_defaults_read /Library/Preferences/com.apple.SoftwareUpdate AutomaticCheckEnabled)" || check_enabled=""
    auto_update="$(_audit_defaults_read /Library/Preferences/com.apple.commerce AutoUpdate)" || auto_update=""
    if [ "$check_enabled" = "1" ] && [ "$auto_update" = "1" ]; then
        audit_record security auto_updates "Automatic update checks" pass 5 \
            "Automatic check and auto-update are on." "None."
    else
        audit_record security auto_updates "Automatic update checks" warn 5 \
            "Automatic updates are not fully on (may be intentional for privacy)." \
            "Keep macOS updated promptly either way; see 'better-anonymity harden' (manage_updates)."
    fi
}

_audit_check_brew_and_hostname() {
    if _audit_have brew; then
        if brew analytics 2>/dev/null | grep -q "disabled"; then
            audit_record security homebrew_analytics "Homebrew analytics disabled" pass 5 \
                "Homebrew analytics are disabled." "None."
        else
            audit_record security homebrew_analytics "Homebrew analytics disabled" fail 5 \
                "Homebrew analytics are enabled." \
                "Run 'brew analytics off' or 'better-anonymity harden' (secure_homebrew)."
        fi
    else
        _audit_skip security homebrew_analytics "Homebrew analytics disabled" 5 "brew not available"
    fi

    if _audit_have scutil; then
        local computer_name
        computer_name="$(scutil --get ComputerName 2>/dev/null)" || computer_name=""
        case "$computer_name" in
            Mac|MacBook|"")
                audit_record security hostname "Hostname does not identify owner" pass 5 \
                    "ComputerName is generic (${computer_name:-unset})." "None."
                ;;
            *)
                audit_record security hostname "Hostname does not identify owner" warn 5 \
                    "ComputerName may identify the owner: $computer_name" \
                    "Optional (off in the balanced profile): rename manually, or preview 'better-anonymity --profile aggressive --dry-run harden' (anonymize_hostname)."
                ;;
        esac
    else
        _audit_skip security hostname "Hostname does not identify owner" 5 "scutil not available"
    fi
}

# --- DNS / network checks (verify-dns) ---------------------------------

_audit_check_dns() {
    local service="${PLATFORM_ACTIVE_SERVICE:-Wi-Fi}"
    if ! _audit_have networksetup; then
        _audit_skip dns dns_servers "Encrypted/local DNS servers" 15 "networksetup not available"
        _audit_skip dns proxy_http "HTTP proxy (Privoxy)" 5 "networksetup not available"
        _audit_skip dns proxy_socks "SOCKS proxy (Tor)" 5 "networksetup not available"
        _audit_skip dns ipv6 "IPv6 leak posture" 5 "networksetup not available"
    else
        local dns
        dns="$(networksetup -getdnsservers "$service" 2>/dev/null | tr '\n' ' ' | sed 's/^ *//; s/ *$//')" || dns=""
        case "$dns" in
            *127.0.0.1*|*9.9.9.9*|*149.112.112.112*|*1.1.1.1*|*1.0.0.1*|*194.242.2.*)
                audit_record dns dns_servers "Encrypted/local DNS servers" pass 15 \
                    "DNS for $service: $dns" "None."
                ;;
            ""|*"aren't any"*)
                audit_record dns dns_servers "Encrypted/local DNS servers" fail 15 \
                    "No DNS servers set for $service (DHCP/ISP default)." \
                    "Set one with 'better-anonymity dns quad9' (or mullvad/cloudflare/dnscrypt-proxy); preview with --dry-run."
                ;;
            *)
                audit_record dns dns_servers "Encrypted/local DNS servers" warn 15 \
                    "Unrecognised DNS for $service: $dns" \
                    "Verify this resolver is intentional; otherwise 'better-anonymity dns quad9' (preview with --dry-run)."
                ;;
        esac

        local proxy_out
        proxy_out="$(networksetup -getwebproxy "$service" 2>/dev/null)" || proxy_out=""
        if printf '%s' "$proxy_out" | grep -q "Enabled: Yes" \
            && printf '%s' "$proxy_out" | grep -q "127.0.0.1" \
            && printf '%s' "$proxy_out" | grep -q "8118"; then
            audit_record dns proxy_http "HTTP proxy (Privoxy)" pass 5 \
                "HTTP proxy is Privoxy (127.0.0.1:8118) on $service." "None."
        elif printf '%s' "$proxy_out" | grep -q "Enabled: Yes"; then
            audit_record dns proxy_http "HTTP proxy (Privoxy)" warn 5 \
                "An HTTP proxy is enabled on $service but is not Privoxy 127.0.0.1:8118." \
                "Verify the proxy is intentional; 'better-anonymity network-anon' sets Privoxy, 'network-open' clears proxies."
        else
            audit_record dns proxy_http "HTTP proxy (Privoxy)" warn 5 \
                "No HTTP proxy on $service (fine unless anonymity mode is expected)." \
                "Optional: 'better-anonymity network-anon' enables Privoxy/Tor proxies (preview with --dry-run)."
        fi

        proxy_out="$(networksetup -getsocksfirewallproxy "$service" 2>/dev/null)" || proxy_out=""
        if printf '%s' "$proxy_out" | grep -q "Enabled: Yes" \
            && printf '%s' "$proxy_out" | grep -q "127.0.0.1" \
            && printf '%s' "$proxy_out" | grep -q "9050"; then
            audit_record dns proxy_socks "SOCKS proxy (Tor)" pass 5 \
                "SOCKS proxy is Tor (127.0.0.1:9050) on $service." "None."
        elif printf '%s' "$proxy_out" | grep -q "Enabled: Yes"; then
            audit_record dns proxy_socks "SOCKS proxy (Tor)" warn 5 \
                "A SOCKS proxy is enabled on $service but is not Tor 127.0.0.1:9050." \
                "Verify the proxy is intentional; 'better-anonymity network-open' clears proxies."
        else
            audit_record dns proxy_socks "SOCKS proxy (Tor)" warn 5 \
                "No SOCKS proxy on $service (fine unless Tor routing is expected)." \
                "Optional: 'better-anonymity network-anon' enables Tor SOCKS (preview with --dry-run)."
        fi

        local ipv6_line
        ipv6_line="$(networksetup -getinfo "$service" 2>/dev/null | grep '^IPv6:')" || ipv6_line=""
        case "$ipv6_line" in
            *[Oo]ff*)
                audit_record dns ipv6 "IPv6 leak posture" pass 5 \
                    "IPv6 is off on $service." "None."
                ;;
            "")
                _audit_skip dns ipv6 "IPv6 leak posture" 5 "IPv6 state not readable for $service"
                ;;
            *)
                audit_record dns ipv6 "IPv6 leak posture" warn 5 \
                    "IPv6 is enabled on $service (potential leak outside tunnels; kept on by the balanced profile for compatibility)." \
                    "If your VPN/Tor setup does not cover IPv6, preview 'better-anonymity --profile aggressive --dry-run harden' (disable_ipv6)."
                ;;
        esac
    fi

    if _audit_have scutil; then
        if scutil --dns 2>/dev/null | head -n 20 | grep -q "127.0.0.1"; then
            audit_record dns resolver_localhost "System resolver via localhost" pass 10 \
                "System resolver points at 127.0.0.1 (local DNSCrypt/Unbound)." "None."
        else
            audit_record dns resolver_localhost "System resolver via localhost" warn 10 \
                "System resolver is not localhost (fine with an encrypted upstream resolver)." \
                "Optional: 'better-anonymity dns dnscrypt-proxy' plus the local resolver service."
        fi
    else
        _audit_skip dns resolver_localhost "System resolver via localhost" 10 "scutil not available"
    fi
}

_audit_check_dnssec() {
    # Only called with --dnssec: this probes the local resolver.
    if ! _audit_have dig; then
        _audit_skip dns dnssec_valid "DNSSEC valid signature accepted" 10 "dig not available"
        _audit_skip dns dnssec_invalid "DNSSEC invalid signature rejected" 5 "dig not available"
        return
    fi
    local out
    out="$(dig +dnssec icann.org @127.0.0.1 2>/dev/null)" || out=""
    if printf '%s' "$out" | grep -q "NOERROR" && printf '%s' "$out" | grep -q "ad"; then
        audit_record dns dnssec_valid "DNSSEC valid signature accepted" pass 10 \
            "icann.org validated via 127.0.0.1 (NOERROR + ad flag)." "None."
    else
        audit_record dns dnssec_valid "DNSSEC valid signature accepted" fail 10 \
            "DNSSEC validation via 127.0.0.1 did not verify icann.org." \
            "Ensure a validating local resolver (Unbound/DNSCrypt) is running and DNS points at 127.0.0.1."
    fi
    out="$(dig www.dnssec-failed.org @127.0.0.1 2>/dev/null)" || out=""
    if printf '%s' "$out" | grep -q "SERVFAIL"; then
        audit_record dns dnssec_invalid "DNSSEC invalid signature rejected" pass 5 \
            "dnssec-failed.org correctly rejected (SERVFAIL)." "None."
    else
        audit_record dns dnssec_invalid "DNSSEC invalid signature rejected" fail 5 \
            "dnssec-failed.org was not rejected by 127.0.0.1." \
            "Ensure a validating local resolver (Unbound/DNSCrypt) is running and DNS points at 127.0.0.1."
    fi
}

# --- Tools / diagnosis checks ------------------------------------------

_audit_app_installed() {
    local app_name="$1"
    local dirs="${BA_AUDIT_APP_DIRS:-/Applications:$HOME/Applications:/System/Applications}"
    local dir old_ifs="$IFS"
    IFS=":"
    # shellcheck disable=SC2086 # $dirs is a colon-separated list by design
    for dir in $dirs; do
        IFS="$old_ifs"
        if [ -d "$dir/$app_name" ]; then
            return 0
        fi
        IFS=":"
    done
    IFS="$old_ifs"
    return 1
}

_audit_check_tool() {
    # _audit_check_tool <id> <title> <weight> <command-or-empty> <app-or-empty> <remediation>
    local id="$1" title="$2" weight="$3" cmd="$4" app="$5" remediation="$6"
    if [ -n "$cmd" ] && _audit_have "$cmd"; then
        audit_record tools "$id" "$title" pass "$weight" \
            "$cmd found in PATH." "None."
    elif [ -n "$app" ] && _audit_app_installed "$app"; then
        audit_record tools "$id" "$title" pass "$weight" \
            "$app is installed." "None."
    else
        audit_record tools "$id" "$title" fail "$weight" \
            "Not found${cmd:+ (no $cmd in PATH)}${app:+ and no $app}." "$remediation"
    fi
}

_audit_check_tools() {
    _audit_check_tool tor "Tor installed" 10 tor "" \
        "Install with 'better-anonymity install tor' (preview with --dry-run)."
    _audit_check_tool tor_browser "Tor Browser installed" 10 "" "Tor Browser.app" \
        "Install with 'better-anonymity install tor-browser' (preview with --dry-run)."
    _audit_check_tool i2p "I2P installed" 5 i2p "" \
        "Install with 'better-anonymity install i2p' (preview with --dry-run)."
    _audit_check_tool privoxy "Privoxy installed" 5 privoxy "" \
        "Install with 'better-anonymity install privoxy' (preview with --dry-run)."
    _audit_check_tool gpg "GPG installed" 5 gpg "" \
        "Install with 'better-anonymity install gpg' (preview with --dry-run)."
    _audit_check_tool signal "Signal installed" 5 "" "Signal.app" \
        "Install with 'better-anonymity install signal' (preview with --dry-run)."
    _audit_check_tool keepassxc "KeePassXC installed" 5 keepassxc "KeePassXC.app" \
        "Install with 'better-anonymity install keepassxc' (preview with --dry-run)."

    local ff_profiles="${BA_AUDIT_FIREFOX_PROFILES:-$HOME/Library/Application Support/Firefox/Profiles}"
    if [ -d "$ff_profiles" ]; then
        if find "$ff_profiles" -maxdepth 2 -name "user.js" 2>/dev/null | grep -q "user.js"; then
            audit_record tools firefox_userjs "Hardened Firefox user.js present" pass 10 \
                "A user.js exists in a Firefox profile." "None."
        else
            audit_record tools firefox_userjs "Hardened Firefox user.js present" warn 10 \
                "Firefox profiles exist but no user.js hardening was found." \
                "Apply with 'better-anonymity harden browser' (preview with --dry-run)."
        fi
    elif _audit_app_installed "Firefox.app"; then
        audit_record tools firefox_userjs "Hardened Firefox user.js present" warn 10 \
            "Firefox is installed but no profiles directory was found." \
            "Launch Firefox once, then 'better-anonymity harden browser' (preview with --dry-run)."
    else
        _audit_skip tools firefox_userjs "Hardened Firefox user.js present" 10 \
            "Firefox not installed (Tor Browser is the stronger default)"
    fi
}

# --- Scoring / rendering ------------------------------------------------

# Echo "earned possible" for a category (or "all"), warn = half weight.
_audit_score_parts() {
    awk -F '\t' -v cat="$1" '
        cat != "all" && $1 != cat { next }
        $4 == "pass" { earned += $5; possible += $5 }
        $4 == "warn" { earned += $5 / 2; possible += $5 }
        $4 == "fail" { possible += $5 }
        END { printf "%g %g", earned, possible }
    ' "$_AUDIT_RECORDS_FILE"
}

_audit_percent() {
    # _audit_percent <earned> <possible> -> integer percent or "n/a"
    awk -v e="$1" -v p="$2" 'BEGIN {
        if (p <= 0) { print "n/a" } else { printf "%d", (e * 100 / p) + 0.5 }
    }'
}

_audit_grade() {
    case "$1" in
        n/a) echo "n/a" ;;
        *)
            if [ "$1" -ge 90 ]; then echo "A"
            elif [ "$1" -ge 80 ]; then echo "B"
            elif [ "$1" -ge 70 ]; then echo "C"
            elif [ "$1" -ge 60 ]; then echo "D"
            else echo "F"
            fi
            ;;
    esac
}

_audit_counts() {
    awk -F '\t' '
        { count[$4]++ }
        END { printf "%d %d %d %d", count["pass"], count["warn"], count["fail"], count["skip"] }
    ' "$_AUDIT_RECORDS_FILE"
}

_audit_render_text() {
    local earned possible percent pass_count warn_count fail_count skip_count
    read -r earned possible <<EOF
$(_audit_score_parts all)
EOF
    percent="$(_audit_percent "$earned" "$possible")"
    read -r pass_count warn_count fail_count skip_count <<EOF
$(_audit_counts)
EOF

    echo "better-anonymity audit (unified diagnose + verify-security + verify-dns)"
    echo "Profile: ${BA_PROFILE:-balanced} (from ${BA_PROFILE_SOURCE:-default})"
    echo "Score: ${percent}/100 (grade $(_audit_grade "$percent"))  pass=$pass_count warn=$warn_count fail=$fail_count skip=$skip_count"
    local category cat_earned cat_possible cat_percent
    for category in security dns tools; do
        read -r cat_earned cat_possible <<EOF
$(_audit_score_parts "$category")
EOF
        cat_percent="$(_audit_percent "$cat_earned" "$cat_possible")"
        echo "  $category: ${cat_percent}/100"
    done
    echo ""

    local cat id title status weight detail remediation label
    while IFS="$(printf '\t')" read -r cat id title status weight detail remediation; do
        case "$status" in
            pass) label="PASS" ;;
            warn) label="WARN" ;;
            fail) label="FAIL" ;;
            *) label="SKIP" ;;
        esac
        echo "[$label] ($cat) $title"
        echo "       $detail"
        if [ "$status" != "pass" ] && [ "$remediation" != "None." ]; then
            echo "       Fix: $remediation"
        fi
    done < "$_AUDIT_RECORDS_FILE"
    echo ""
    echo "Audit is read-only: nothing was changed. Preview fixes with --dry-run."
}

_audit_render_markdown() {
    local earned possible percent pass_count warn_count fail_count skip_count
    read -r earned possible <<EOF
$(_audit_score_parts all)
EOF
    percent="$(_audit_percent "$earned" "$possible")"
    read -r pass_count warn_count fail_count skip_count <<EOF
$(_audit_counts)
EOF

    echo "# better-anonymity audit"
    echo ""
    echo "- Profile: \`${BA_PROFILE:-balanced}\` (from ${BA_PROFILE_SOURCE:-default})"
    echo "- Score: **${percent}/100** (grade $(_audit_grade "$percent"))"
    echo "- Checks: $pass_count pass, $warn_count warn, $fail_count fail, $skip_count skip"
    local category cat_earned cat_possible cat_percent
    for category in security dns tools; do
        read -r cat_earned cat_possible <<EOF
$(_audit_score_parts "$category")
EOF
        cat_percent="$(_audit_percent "$cat_earned" "$cat_possible")"
        echo "- $category: ${cat_percent}/100"
    done
    echo ""
    echo "| Status | Category | Check | Detail | Remediation |"
    echo "|---|---|---|---|---|"
    local cat id title status weight detail remediation
    while IFS="$(printf '\t')" read -r cat id title status weight detail remediation; do
        # Escape pipes for Markdown tables.
        detail="$(printf '%s' "$detail" | tr '|' '/')"
        remediation="$(printf '%s' "$remediation" | tr '|' '/')"
        echo "| $status | $cat | $title | $detail | $remediation |"
    done < "$_AUDIT_RECORDS_FILE"
    echo ""
    echo "_Read-only report: nothing was changed. Preview fixes with \`--dry-run\`._"
}

_audit_render_json() {
    if ! _audit_have python3; then
        error "python3 is required for --format json."
        return 1
    fi
    BA_AUDIT_PROFILE="${BA_PROFILE:-balanced}" \
    BA_AUDIT_PROFILE_SOURCE="${BA_PROFILE_SOURCE:-default}" \
    python3 - "$_AUDIT_RECORDS_FILE" <<'PYEOF'
import json
import os
import sys
from datetime import datetime, timezone

checks = []
with open(sys.argv[1]) as handle:
    for line in handle:
        parts = line.rstrip("\n").split("\t")
        if len(parts) != 7:
            continue
        category, check_id, title, status, weight, detail, remediation = parts
        checks.append({
            "category": category,
            "id": check_id,
            "title": title,
            "status": status,
            "weight": int(weight),
            "detail": detail,
            "remediation": remediation,
        })


def score(subset):
    earned = sum(c["weight"] if c["status"] == "pass"
                 else c["weight"] / 2 if c["status"] == "warn" else 0
                 for c in subset)
    possible = sum(c["weight"] for c in subset if c["status"] != "skip")
    if possible <= 0:
        return None
    return int(earned * 100 / possible + 0.5)


def grade(value):
    if value is None:
        return "n/a"
    for threshold, letter in ((90, "A"), (80, "B"), (70, "C"), (60, "D")):
        if value >= threshold:
            return letter
    return "F"


overall = score(checks)
report = {
    "tool": "better-anonymity audit",
    "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "profile": os.environ.get("BA_AUDIT_PROFILE", "balanced"),
    "profile_source": os.environ.get("BA_AUDIT_PROFILE_SOURCE", "default"),
    "score": overall,
    "grade": grade(overall),
    "counts": {status: sum(1 for c in checks if c["status"] == status)
               for status in ("pass", "warn", "fail", "skip")},
    "categories": {
        category: {"score": score([c for c in checks
                                   if c["category"] == category])}
        for category in ("security", "dns", "tools")
    },
    "checks": checks,
}
print(json.dumps(report, indent=2))
PYEOF
}

# audit_run [--format text|markdown|json] [--output PATH] [--dnssec]
audit_run() {
    local format="text"
    local output=""
    local dnssec=0
    while [ $# -gt 0 ]; do
        case "$1" in
            --format)
                if [ $# -lt 2 ]; then
                    error "Usage: better-anonymity audit [--format text|markdown|json] [--output PATH] [--dnssec]"
                    return 2
                fi
                format="$2"
                shift 2
                ;;
            --format=*)
                format="${1#--format=}"
                shift
                ;;
            --output)
                if [ $# -lt 2 ]; then
                    error "Usage: better-anonymity audit [--format text|markdown|json] [--output PATH] [--dnssec]"
                    return 2
                fi
                output="$2"
                shift 2
                ;;
            --output=*)
                output="${1#--output=}"
                shift
                ;;
            --dnssec)
                dnssec=1
                shift
                ;;
            *)
                error "Unknown audit option: $1"
                error "Usage: better-anonymity audit [--format text|markdown|json] [--output PATH] [--dnssec]"
                return 2
                ;;
        esac
    done
    case "$format" in
        text|markdown|md|json) ;;
        *)
            error "Unknown audit format: $format (valid: text, markdown, json)"
            return 2
            ;;
    esac
    if [ "$format" = "md" ]; then
        format="markdown"
    fi

    _AUDIT_RECORDS_FILE="$(mktemp "${TMPDIR:-/tmp}/better-anonymity-audit.XXXXXX")" || return 1

    _audit_check_firewall
    _audit_check_filevault_sip_gatekeeper
    _audit_check_defaults_based
    _audit_check_brew_and_hostname
    _audit_check_dns
    if [ "$dnssec" -eq 1 ]; then
        _audit_check_dnssec
    else
        _audit_skip dns dnssec_valid "DNSSEC valid signature accepted" 10 \
            "not probed (pass --dnssec to test the local resolver)"
        _audit_skip dns dnssec_invalid "DNSSEC invalid signature rejected" 5 \
            "not probed (pass --dnssec to test the local resolver)"
    fi
    _audit_check_tools

    local rendered status=0
    case "$format" in
        text) rendered="$(_audit_render_text)" ;;
        markdown) rendered="$(_audit_render_markdown)" ;;
        json) rendered="$(_audit_render_json)" || status=$? ;;
    esac
    rm -f "$_AUDIT_RECORDS_FILE"
    _AUDIT_RECORDS_FILE=""

    if [ "$status" -ne 0 ]; then
        return "$status"
    fi

    if [ -n "$output" ]; then
        if type dryrun_enabled >/dev/null 2>&1 && dryrun_enabled; then
            printf '%s\n' "$rendered"
            echo "[DRY-RUN] would write audit report to: $output (not written)"
            return 0
        fi
        if ! printf '%s\n' "$rendered" > "$output"; then
            error "Could not write audit report to: $output"
            return 1
        fi
        echo "Audit report written to: $output"
    else
        printf '%s\n' "$rendered"
    fi
    return 0
}
