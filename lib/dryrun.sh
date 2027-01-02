#!/bin/bash

# lib/dryrun.sh
# Dry-run support: BETTER_ANONYMITY_DRY_RUN=1 (set by --dry-run in
# bin/better-anonymity, or directly in the environment).
#
# Guarantee and mechanism
# -----------------------
# The guarantee ("applies nothing") is enforced at the CLI entrypoint:
# in dry-run mode bin/better-anonymity never dispatches a mutating (or
# interactive) command to lib code. It calls dryrun_plan_for_command()
# below, which prints what would run and exits. The only commands that
# still execute in dry-run mode are the read-only `audit`/`profiles`
# reports (audit --output is suppressed) and help/version.
#
# Why not just hook the execution wrappers? Because existing lib code
# also mutates directly (rm/cp/defaults write/redirections), bypassing
# core.sh wrappers. Hooks alone would make dry-run a lie. So:
#   * dryrun_plan_for_command: entrypoint-level plan (per-setting for
#     `harden`/`misc-harden`, concrete for `dns`, entrypoint-level for
#     the rest).
#   * run_cmd / run_sudo_cmd: the wrapper new/updated lib code should
#     use for every mutating command. In dry-run it prints the quoted
#     command instead of executing it.
#   * dryrun_install_hooks: defense-in-depth. Replaces core.sh mutating
#     choke points (execute_sudo, execute_brew, ...) with print-only
#     versions, so if lib code is reached in dry-run mode anyway, its
#     wrapped mutations still do not execute. Direct mutations in lib
#     code are NOT covered by hooks; migrating those call sites to
#     run_cmd is the integration follow-up.
#
# This file only defines functions; sourcing it changes nothing.

dryrun_enabled() {
    [ "${BETTER_ANONYMITY_DRY_RUN:-0}" = "1" ]
}

# Print a command line shell-quoted, e.g. [DRY-RUN] would run: defaults write ...
dryrun_print_cmd() {
    local quoted=""
    local arg
    for arg in "$@"; do
        quoted="${quoted}$(printf '%q' "$arg") "
    done
    echo "[DRY-RUN] would run: ${quoted% }"
}

dryrun_note() {
    echo "[DRY-RUN] $*"
}

# run_cmd <command> [args...]
# The mutating-command wrapper for lib code. Executes normally, or
# prints and returns success in dry-run mode.
run_cmd() {
    if dryrun_enabled; then
        dryrun_print_cmd "$@"
        return 0
    fi
    "$@"
}

# run_sudo_cmd <command> [args...] -- run_cmd through sudo when needed.
run_sudo_cmd() {
    if dryrun_enabled; then
        dryrun_print_cmd sudo "$@"
        return 0
    fi
    if [ "$(id -u)" -eq 0 ]; then
        "$@"
    else
        sudo "$@"
    fi
}

# Defense-in-depth hooks over core.sh choke points. Call after core.sh
# is sourced, only in dry-run mode. Each hook prints instead of acting.
# shellcheck disable=SC2329 # hooks replace core.sh functions; invoked by lib callers, not here
dryrun_install_hooks() {
    execute_sudo() {
        local desc="$1"
        shift
        dryrun_note "would run with sudo ($desc):"
        dryrun_print_cmd sudo "$@"
    }
    execute_brew() {
        local desc="$1"
        shift
        dryrun_note "would run brew ($desc):"
        dryrun_print_cmd brew "$@"
    }
    execute_with_spinner() {
        local desc="$1"
        shift
        dryrun_note "would run ($desc):"
        dryrun_print_cmd "$@"
    }
    manage_service() {
        dryrun_print_cmd brew services "$1" "$2"
    }
    install_brew_package() {
        dryrun_print_cmd brew install "$1"
    }
    install_cask_package() {
        dryrun_print_cmd brew install --cask "$1"
    }
    check_config_and_backup() {
        # Simulate "config differs" (core.sh return 10) so dependent
        # steps are shown in the plan too; nothing is copied.
        dryrun_note "would back up (if present) and install config: $1 -> $2"
        return 10
    }
    sed_in_place() {
        dryrun_note "would edit in place: sed '$1' $2"
    }
    start_sudo_keepalive() {
        dryrun_note "would validate sudo and start sudo keepalive (skipped)"
        return 0
    }
    ensure_root() {
        dryrun_note "would re-exec with sudo for administrator privileges (skipped)"
        return 0
    }
    require_root() {
        dryrun_note "would re-exec with sudo for administrator privileges (skipped)"
        return 0
    }
    ask_confirmation() {
        # Answer yes so the full plan is shown; hooks/plan mode mean
        # nothing behind the prompt actually executes.
        dryrun_note "would ask: $1 [y/N] (dry-run assumes yes to show the full plan)"
        return 0
    }
}

# Per-setting plan for `harden`, from the effective (profile-resolved)
# settings. Requires profiles.sh; uses config_get via
# profile_effective_value so the plan matches hardening_run_all.
dryrun_plan_harden() {
    local key func value
    dryrun_note "harden with profile '${BA_PROFILE:-balanced}' (from ${BA_PROFILE_SOURCE:-default}):"
    dryrun_note "would validate sudo, offer a settings backup, then run each enabled step:"
    while read -r key func; do
        value="$(profile_effective_value "$key")"
        if [ "$value" = "true" ]; then
            echo "[DRY-RUN]   would run: $func  (hardening.$key = true)"
        else
            echo "[DRY-RUN]   skipped:   $func  (hardening.$key = false)"
        fi
    done <<EOF
$(profile_hardening_steps)
EOF
}

# misc-harden runs a fixed subset; bin gates the keyed steps on the
# effective settings, so the plan mirrors that gating.
dryrun_plan_misc_harden() {
    local pair key func value
    dryrun_note "misc-harden with profile '${BA_PROFILE:-balanced}':"
    for pair in \
        "harden_finder hardening_harden_finder" \
        "disable_bonjour hardening_disable_bonjour" \
        "secure_sudoers hardening_secure_sudoers" \
        "set_umask hardening_set_umask" \
        "disable_analytics hardening_disable_analytics" \
        "remove_guest hardening_remove_guest"; do
        key="${pair%% *}"
        func="${pair##* }"
        value="$(profile_effective_value "$key")"
        if [ "$value" = "true" ]; then
            echo "[DRY-RUN]   would run: $func  (hardening.$key = true)"
        else
            echo "[DRY-RUN]   skipped:   $func  (hardening.$key = false)"
        fi
    done
    if profile_disruptive_allowed; then
        echo "[DRY-RUN]   would run: hardening_privacy_tweaks  (disruptive; profile '${BA_PROFILE:-balanced}')"
        echo "[DRY-RUN]   would run: hardening_reset_tcc  (disruptive; profile '${BA_PROFILE:-balanced}')"
    else
        echo "[DRY-RUN]   skipped:   hardening_privacy_tweaks  (disruptive; needs --profile aggressive|lockdown)"
        echo "[DRY-RUN]   skipped:   hardening_reset_tcc  (disruptive; needs --profile aggressive|lockdown)"
    fi
}

# dryrun_plan_for_command <command> [args...]
# Prints the plan for a command in dry-run mode. Returns 0 when the
# command is known (plan printed), 1 for an unknown command, 2 for a
# known command with invalid arguments (mirroring real dispatch).
dryrun_plan_for_command() {
    local command_name="$1"
    shift
    local subcommand="${1:-}"

    case "$command_name" in
        menu|"")
            dryrun_note "would launch the interactive menu (not started in dry-run mode)"
            ;;
        harden)
            if [ "$subcommand" = "browser" ]; then
                dryrun_note "would inject the offline user.js into active Firefox/LibreWolf profiles (harden_browser_profiles)"
            else
                dryrun_plan_harden
            fi
            ;;
        misc-harden)
            dryrun_plan_misc_harden
            ;;
        dns)
            local servers=""
            case "$subcommand" in
                localhost|dnscrypt-proxy|dnscrypt|unbound) servers="127.0.0.1" ;;
                quad9) servers="9.9.9.9 149.112.112.112" ;;
                mullvad) servers="194.242.2.2 194.242.2.3" ;;
                cloudflare) servers="1.1.1.1 1.0.0.1" ;;
                default|dhcp|empty|system) servers="empty (DHCP/system default)" ;;
                "")
                    error "Usage: better-anonymity dns [dnscrypt-proxy|quad9|mullvad|cloudflare|localhost|default]"
                    return 2
                    ;;
                *)
                    error "Unknown DNS provider: $subcommand"
                    return 2
                    ;;
            esac
            # shellcheck disable=SC2086 # $servers is a fixed word list above
            dryrun_print_cmd sudo networksetup -setdnsservers "${PLATFORM_ACTIVE_SERVICE:-<active network service>}" $servers
            ;;
        install)
            if [ -z "$subcommand" ] || [ "$subcommand" = "cli" ]; then
                dryrun_note "would install global CLI aliases (lifecycle_install_cli)"
            else
                case "$subcommand" in
                    tor|tor-browser|privoxy|gpg|dnscrypt|dnscrypt-proxy|pingbar|unbound|firefox|firefox-extensions|keepassxc|signal|telegram|session|linkliar|onionshare|i2p)
                        dryrun_note "would download/install and configure: $subcommand"
                        ;;
                    *)
                        error "Unknown tool: $subcommand"
                        return 2
                        ;;
                esac
            fi
            ;;
        setup|auto)
            dryrun_note "would run the first-time setup wizard (lifecycle_setup) with profile '${BA_PROFILE:-balanced}'"
            dryrun_plan_harden
            ;;
        daily)
            dryrun_note "would run daily health checks, verification and blocklist updates (lifecycle_daily)"
            ;;
        update)
            dryrun_note "would update better-anonymity via git pull (lifecycle_update)"
            ;;
        uninstall)
            dryrun_note "would remove global CLI aliases (lifecycle_uninstall)"
            ;;
        cleanup|cleanup-metadata)
            dryrun_note "would delete system/browser caches, logs and tracking metadata (cleanup_metadata); nothing deleted"
            ;;
        update-hosts)
            dryrun_note "would download the StevenBlack hosts blocklist and install it (network_update_hosts)"
            ;;
        network-open)
            dryrun_note "would stop anonymity services, disable proxies and reset DNS to DHCP (network_restore_default)"
            ;;
        network-anon)
            dryrun_note "would start DNSCrypt/Unbound/Privoxy/Tor/I2P, set DNS to 127.0.0.1 and enable system proxies (network_enable_anonymity)"
            ;;
        firewall)
            case "$subcommand" in
                blocklist) dryrun_note "would download threat-intel IP lists and load them into pfctl (firewall_enable_blocklist)" ;;
                unblock) dryrun_note "would remove the pfctl blocklist (firewall_disable_blocklist)" ;;
                *)
                    error "Usage: better-anonymity firewall [blocklist|unblock]"
                    return 2
                    ;;
            esac
            ;;
        wifi)
            case "$subcommand" in
                audit) dryrun_note "would run the read-only Wi-Fi audit (wifi_audit)" ;;
                spoof-mac|spoof) dryrun_note "would spoof the Wi-Fi MAC address (wifi_spoof_mac)" ;;
                daemon-on) dryrun_note "would install the MAC-spoof launch daemon (wifi_install_spoof_daemon)" ;;
                daemon-off) dryrun_note "would remove the MAC-spoof launch daemon (wifi_uninstall_spoof_daemon)" ;;
                *)
                    error "Usage: better-anonymity wifi [audit|spoof-mac|daemon-on|daemon-off]"
                    return 2
                    ;;
            esac
            ;;
        ssh)
            case "$subcommand" in
                audit-sshd) dryrun_note "would run the read-only sshd audit (ssh_check_sshd_status)" ;;
                harden-sshd) dryrun_note "would install the hardened sshd_config and validate it (ssh_harden_sshd)" ;;
                harden-client) dryrun_note "would install the hardened SSH client config (ssh_harden_client)" ;;
                hash-hosts) dryrun_note "would hash ~/.ssh/known_hosts entries (ssh_hash_hosts)" ;;
                "") dryrun_note "would launch the interactive SSH menu (not started in dry-run mode)" ;;
                *)
                    error "Usage: better-anonymity ssh [audit-sshd|harden-sshd|harden-client|hash-hosts]"
                    return 2
                    ;;
            esac
            ;;
        tor)
            dryrun_note "would run Tor service command '${subcommand:-status}' (tor_dispatcher)"
            ;;
        multitor)
            dryrun_note "would run multi-Tor command '${subcommand:-status}' (better_anonymity.multitor)"
            ;;
        transports)
            dryrun_note "would inspect available pluggable transport binaries (read-only)"
            ;;
        net-snapshot)
            dryrun_note "would run network snapshot command '${subcommand:-status}' (better_anonymity.network_snapshot)"
            ;;
        i2p)
            dryrun_note "would run I2P service command '${subcommand:-status}' (i2p_manager)"
            ;;
        captive|captive-monitor)
            dryrun_note "would run captive portal command '${subcommand:-monitor}' (captive_dispatcher)"
            ;;
        vault)
            case "$subcommand" in
                write|w) dryrun_note "would write vault entry '${2:-<key>}' (vault_write)" ;;
                read|r|list|l) dryrun_note "would run the read-only vault command '$subcommand'" ;;
                *)
                    error "Usage: better-anonymity vault [write|read|list]"
                    return 2
                    ;;
            esac
            ;;
        backup)
            case "$subcommand" in
                encrypt) dryrun_note "would encrypt '${2:-<source_dir>}' to '${3:-<dest_file>}' (backup_encrypt_dir)" ;;
                decrypt) dryrun_note "would decrypt '${2:-<file>}' (backup_decrypt_dir)" ;;
                volume|create-volume) dryrun_note "would create encrypted volume '${2:-<name>}' (${3:-<size>}) (backup_create_volume)" ;;
                audit|audit-tm) dryrun_note "would run the read-only Time Machine audit (backup_audit_timemachine)" ;;
                *)
                    error "Usage: better-anonymity backup [encrypt|decrypt|volume|audit]"
                    return 2
                    ;;
            esac
            ;;
        harden-firefox)
            dryrun_note "would harden Firefox profiles (harden_firefox)"
            ;;
        setup-gpg)
            dryrun_note "would set up GPG configuration/keys (setup_gpg)"
            ;;
        diagnose|verify-security|verify-dns|check-update|generate-password)
            dryrun_note "would run the read-only command '$command_name' (no changes; use 'audit' for the unified scored report)"
            ;;
        test)
            dryrun_note "would run the unit test suite (not run in dry-run mode)"
            ;;
        *)
            return 1
            ;;
    esac
    dryrun_note "dry-run only: nothing was applied."
    return 0
}
