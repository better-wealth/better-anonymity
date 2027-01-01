#!/bin/bash

# lib/profiles.sh
# Hardening profiles: named presets over config/settings.json "hardening" keys.
#
# Profiles
#   balanced   Safer defaults (the shipped config/settings.json). The four
#              most disruptive / hard-to-reverse settings are OFF:
#              disable_ipv6, anonymize_hostname, remove_guest,
#              secure_sudoers. Lockdown Mode is also off.
#   aggressive The previous shipped defaults: balanced plus those four
#              settings ON. Lockdown Mode still off.
#   lockdown   Every hardening setting ON, including ensure_lockdown.
#
# Selection precedence (highest first):
#   1. CLI flag        --profile <name>   (authoritative: preset wins)
#   2. Environment     BETTER_ANONYMITY_PROFILE=<name> (authoritative)
#   3. config/settings.json  "profile": "<name>"
#      (base layer only: explicit "hardening" values in the same file
#       override the preset, so hand-edits keep working)
#   4. balanced
#
# How a profile takes effect without rewriting lib/macos_hardening.sh:
# profile_materialize_config_dir writes an *effective* settings.json (all
# 21 hardening keys resolved) into a temporary config directory that
# symlinks every other entry of the real config dir, then points
# CONFIG_DIR at it. core.sh config_get() therefore returns profile values
# for hardening_run_all and any other config_get caller, and a key missing
# from settings.json can no longer fall back to config_get's old
# aggressive-leaning call-site defaults.
#
# This file only defines functions; sourcing it changes nothing.

# All hardening keys, in hardening_run_all order, with the function each
# key gates. Keep in sync with lib/macos_hardening.sh hardening_run_all
# and config/settings.json.
profile_hardening_steps() {
    cat <<'EOF'
update_system hardening_update_system
enable_firewall hardening_enable_firewall
disable_analytics hardening_disable_analytics
configure_privacy hardening_configure_privacy
secure_screen hardening_secure_screen
harden_finder hardening_harden_finder
anonymize_hostname hardening_anonymize_hostname
ensure_filevault hardening_ensure_filevault
ensure_lockdown hardening_ensure_lockdown
secure_homebrew hardening_secure_homebrew
disable_bonjour hardening_disable_bonjour
secure_sudoers hardening_secure_sudoers
set_umask hardening_set_umask
disable_captive_portal hardening_disable_captive_portal
manage_updates hardening_manage_updates
enable_library_validation hardening_enable_library_validation
enable_quarantine hardening_enable_quarantine
remove_guest hardening_remove_guest
secure_terminals hardening_secure_terminals
secure_sleep hardening_secure_sleep
disable_ipv6 hardening_disable_ipv6
EOF
}

profile_names() {
    echo "balanced aggressive lockdown"
}

profile_is_valid() {
    case "$1" in
        balanced|aggressive|lockdown) return 0 ;;
        *) return 1 ;;
    esac
}

profile_describe() {
    case "$1" in
        balanced)
            echo "Safer defaults: disable_ipv6, anonymize_hostname, remove_guest and secure_sudoers OFF; Lockdown Mode off."
            ;;
        aggressive)
            echo "Previous defaults: balanced plus disable_ipv6, anonymize_hostname, remove_guest and secure_sudoers ON; Lockdown Mode off."
            ;;
        lockdown)
            echo "Everything ON, including Lockdown Mode (ensure_lockdown). Most disruptive; review with --dry-run first."
            ;;
        *)
            echo "Unknown profile: $1"
            return 1
            ;;
    esac
}

# profile_setting_value <profile> <key> -> "true" or "false"
profile_setting_value() {
    local profile="$1"
    local key="$2"
    case "$profile" in
        lockdown)
            echo "true"
            ;;
        aggressive)
            if [ "$key" = "ensure_lockdown" ]; then
                echo "false"
            else
                echo "true"
            fi
            ;;
        balanced)
            case "$key" in
                ensure_lockdown|disable_ipv6|anonymize_hostname|remove_guest|secure_sudoers)
                    echo "false"
                    ;;
                *)
                    echo "true"
                    ;;
            esac
            ;;
        *)
            return 1
            ;;
    esac
}

# profile_from_config <settings.json> -> profile name, or empty if unset.
# Prints nothing (and succeeds) when the file/key is absent; fails only
# when the file exists but cannot be parsed.
profile_from_config() {
    local settings_file="$1"
    if [ ! -f "$settings_file" ]; then
        return 0
    fi
    if ! command -v python3 >/dev/null 2>&1; then
        return 0
    fi
    python3 - "$settings_file" <<'PYEOF'
import json
import sys

try:
    with open(sys.argv[1]) as handle:
        data = json.load(handle)
except Exception:
    sys.exit(1)
value = data.get("profile")
if isinstance(value, str):
    print(value)
PYEOF
}

# Resolve the active profile into BA_PROFILE / BA_PROFILE_SOURCE /
# BA_PROFILE_AUTHORITATIVE. $1 = CLI-selected profile (may be empty),
# $2 = settings.json path. Returns 1 with an error on an unknown profile.
profile_resolve() {
    local cli_profile="${1:-}"
    local settings_file="${2:-}"
    local config_profile=""

    BA_PROFILE=""
    BA_PROFILE_SOURCE=""
    BA_PROFILE_AUTHORITATIVE=0

    if [ -n "$cli_profile" ]; then
        BA_PROFILE="$cli_profile"
        BA_PROFILE_SOURCE="--profile flag"
        BA_PROFILE_AUTHORITATIVE=1
    elif [ -n "${BETTER_ANONYMITY_PROFILE:-}" ]; then
        BA_PROFILE="$BETTER_ANONYMITY_PROFILE"
        BA_PROFILE_SOURCE="BETTER_ANONYMITY_PROFILE"
        BA_PROFILE_AUTHORITATIVE=1
    else
        if [ -n "$settings_file" ]; then
            if ! config_profile="$(profile_from_config "$settings_file")"; then
                error "Could not parse $settings_file; fix it or select a profile with --profile."
                return 1
            fi
        fi
        if [ -n "$config_profile" ]; then
            BA_PROFILE="$config_profile"
            BA_PROFILE_SOURCE="config/settings.json"
        else
            BA_PROFILE="balanced"
            BA_PROFILE_SOURCE="default"
        fi
    fi

    if ! profile_is_valid "$BA_PROFILE"; then
        error "Unknown profile: $BA_PROFILE (valid: $(profile_names))"
        return 1
    fi
    export BA_PROFILE BA_PROFILE_SOURCE BA_PROFILE_AUTHORITATIVE
}

# profile_effective_value <key>
# Effective value after profile resolution + materialization. Prefers the
# materialized settings (via core.sh config_get when available) so what
# we print is exactly what hardening_run_all will read.
profile_effective_value() {
    local key="$1"
    if type config_get >/dev/null 2>&1; then
        config_get hardening "$key" "$(profile_setting_value "$BA_PROFILE" "$key")"
    else
        profile_setting_value "$BA_PROFILE" "$key"
    fi
}

profile_cleanup() {
    if [ -n "${BA_PROFILE_TMPDIR:-}" ] && [ -d "$BA_PROFILE_TMPDIR" ]; then
        rm -rf "$BA_PROFILE_TMPDIR"
        BA_PROFILE_TMPDIR=""
    fi
}

# Materialize effective settings and repoint CONFIG_DIR at them.
# Requires BA_PROFILE (see profile_resolve) and CONFIG_DIR to be set.
# Sets BA_ORIGINAL_CONFIG_DIR, BA_EFFECTIVE_SETTINGS, BA_PROFILE_TMPDIR.
# The real config/settings.json is never modified.
profile_materialize_config_dir() {
    if [ -z "${BA_PROFILE:-}" ]; then
        error "profile_materialize_config_dir: no profile resolved"
        return 1
    fi
    if [ -z "${CONFIG_DIR:-}" ]; then
        error "profile_materialize_config_dir: CONFIG_DIR is not set"
        return 1
    fi
    if ! command -v python3 >/dev/null 2>&1; then
        if [ "${BA_PROFILE_AUTHORITATIVE:-0}" -eq 1 ]; then
            error "python3 is required to apply --profile $BA_PROFILE (config_get already depends on it)."
            return 1
        fi
        warn "python3 not found; using config/settings.json as-is (profile '$BA_PROFILE' not materialized)."
        return 0
    fi

    local preset_json=""
    local key func value
    while read -r key func; do
        value="$(profile_setting_value "$BA_PROFILE" "$key")"
        preset_json="${preset_json}\"${key}\": ${value},"
    done <<EOF
$(profile_hardening_steps)
EOF
    preset_json="{${preset_json%,}}"

    local tmpdir
    tmpdir="$(mktemp -d "${TMPDIR:-/tmp}/better-anonymity-config.XXXXXX")" || return 1

    # Symlink every config entry except settings.json so other config
    # assets (browser/user.js, hosts, ...) resolve exactly as before.
    local entry name
    for entry in "$CONFIG_DIR"/* "$CONFIG_DIR"/.[!.]*; do
        [ -e "$entry" ] || continue
        name="$(basename "$entry")"
        if [ "$name" != "settings.json" ]; then
            ln -s "$entry" "$tmpdir/$name"
        fi
    done

    if ! BA_PRESET_JSON="$preset_json" python3 - \
        "$CONFIG_DIR/settings.json" "$tmpdir/settings.json" \
        "$BA_PROFILE" "${BA_PROFILE_AUTHORITATIVE:-0}" <<'PYEOF'
import json
import os
import sys
from collections import OrderedDict

source_path, dest_path, profile, authoritative = sys.argv[1:5]
preset = json.loads(os.environ["BA_PRESET_JSON"], object_pairs_hook=OrderedDict)

data = OrderedDict()
if os.path.isfile(source_path):
    with open(source_path) as handle:
        loaded = json.load(handle, object_pairs_hook=OrderedDict)
    if isinstance(loaded, dict):
        data = loaded

file_hardening = data.get("hardening")
if not isinstance(file_hardening, dict):
    file_hardening = OrderedDict()

effective = OrderedDict()
# Unknown hardening keys from the file are preserved.
for key, value in file_hardening.items():
    if key not in preset:
        effective[key] = value
for key, preset_value in preset.items():
    if authoritative == "1":
        # CLI/env-selected profile is authoritative over the file.
        effective[key] = preset_value
    else:
        # Config-selected profile is a base layer; explicit file
        # values override it, missing keys take the preset value.
        effective[key] = file_hardening.get(key, preset_value)

data["profile"] = profile
data["hardening"] = effective
with open(dest_path, "w") as handle:
    json.dump(data, handle, indent=4)
    handle.write("\n")
PYEOF
    then
        rm -rf "$tmpdir"
        error "Failed to materialize effective settings for profile '$BA_PROFILE'."
        return 1
    fi

    BA_ORIGINAL_CONFIG_DIR="$CONFIG_DIR"
    BA_PROFILE_TMPDIR="$tmpdir"
    BA_EFFECTIVE_SETTINGS="$tmpdir/settings.json"
    CONFIG_DIR="$tmpdir"
    export BA_ORIGINAL_CONFIG_DIR BA_PROFILE_TMPDIR BA_EFFECTIVE_SETTINGS CONFIG_DIR

    # Clean up on exit unless another EXIT trap is already installed
    # (e.g. core.sh start_sudo_keepalive may replace it later; a leftover
    # temp dir under $TMPDIR is then harmless).
    if [ -z "$(trap -p EXIT)" ]; then
        trap profile_cleanup EXIT
    fi
}

# profile_step_enabled <key>
# True when the effective (profile-resolved) hardening setting is on.
# Every entry point that runs hardening steps -- harden, setup/auto,
# the interactive menu, misc-harden -- must gate through this (or
# profile_run_if_enabled) so the balanced safer defaults cannot be
# bypassed by taking a different front door.
profile_step_enabled() {
    [ "$(profile_effective_value "$1")" = "true" ]
}

# profile_run_if_enabled <key> <function>
profile_run_if_enabled() {
    local key="$1"
    local func="$2"
    if profile_step_enabled "$key"; then
        "$func"
    else
        info "Skipping $func (hardening.$key is off in profile '${BA_PROFILE:-balanced}')"
    fi
}

# Disruptive steps with no settings key (TCC reset, privacy tweaks
# that prompt for AirDrop/Spotlight/Bluetooth changes) are opt-in via
# the aggressive/lockdown profiles only. In balanced they never run,
# including under --auto/auto where prompts auto-answer yes.
profile_disruptive_allowed() {
    case "${BA_PROFILE:-balanced}" in
        aggressive|lockdown) return 0 ;;
        *) return 1 ;;
    esac
}

# profile_run_disruptive <function>
profile_run_disruptive() {
    local func="$1"
    if profile_disruptive_allowed; then
        "$func"
    else
        info "Skipping $func (disruptive step; opt in with --profile aggressive or lockdown)"
    fi
}

# Human-readable profile listing + effective settings table.
profiles_print() {
    local name key func value state
    echo "Hardening profiles (select with --profile <name>,"
    echo "BETTER_ANONYMITY_PROFILE=<name>, or \"profile\" in config/settings.json):"
    echo ""
    for name in $(profile_names); do
        if [ "$name" = "${BA_PROFILE:-}" ]; then
            echo "  * $name (active, from ${BA_PROFILE_SOURCE:-unknown})"
        else
            echo "    $name"
        fi
        echo "      $(profile_describe "$name")"
    done
    echo ""
    echo "Effective hardening settings for profile '${BA_PROFILE:-balanced}':"
    while read -r key func; do
        value="$(profile_effective_value "$key")"
        if [ "$value" = "true" ]; then
            state="on "
        else
            state="off"
        fi
        printf '  [%s] %-28s (%s)\n' "$state" "$key" "$func"
    done <<EOF
$(profile_hardening_steps)
EOF
    echo ""
    echo "Preview any command without applying it: better-anonymity --dry-run harden"
}
