#!/usr/bin/env bash

# lib/ssh.sh
# Functions for SSH hardening (Server and Client)

SSH_CONFIG_SRC="$ROOT_DIR/config/ssh/ssh_config"
SSHD_CONFIG_SRC="$ROOT_DIR/config/ssh/sshd_config"

# ssh_check_sshd_status
# Checks if Remote Login is enabled.
ssh_check_sshd_status() {
    info "Checking SSH Server (Remote Login) status..."
    
    local status="Unknown"
    local detail=""
    
    # Method 1: Ask macOS systemsetup (Requires Root)
    # Use 'sudo -n' to check only if we already have privileges, fail silently otherwise.
    if sudo -n systemsetup -getremotelogin 2>/dev/null | grep -q "On"; then
        status="On"
        detail="(Confirmed via systemsetup)"
    elif sudo -n systemsetup -getremotelogin 2>/dev/null | grep -q "Off"; then
         status="Off"
         detail="(Confirmed via systemsetup)"
    else
        # Method 2: Check standard launchd service (Non-Root)
        # com.openssh.sshd is the standard label
        if launchctl list com.openssh.sshd &>/dev/null; then
             status="On"
             detail="(Service com.openssh.sshd is loaded)"
        else
             # Method 3: Port Check (Network)
             if check_port "localhost" 22; then
                 status="On"
                 detail="(Listening on Port 22)"
             else
                 status="Off"
                 detail="(Port 22 closed and service not loaded)"
             fi
        fi
    fi
    
    if [ "$status" == "On" ]; then
        echo -e "Remote Login: ${GREEN}On${NC} $detail"
        warn "Security Risk: Ensure 'Harden SSHD Config' has been run if this is intended."
    else
        echo -e "Remote Login: ${GREEN}Off${NC} $detail"
    fi
    
    echo ""
    ssh_audit_keys
}

# ssh_audit_keys
# Audits private keys in ~/.ssh/ for strong encryption and passphrases
ssh_audit_keys() {
    info "Auditing SSH Private Keys..."
    local ssh_dir="$HOME/.ssh"
    if [ ! -d "$ssh_dir" ]; then
        info "No SSH directory found (~/.ssh)."
        return 0
    fi

    local keys_found=0
    local keys_passed=0
    
    for key in "$ssh_dir"/id_*; do
        # Skip public keys
        if [[ "$key" == *.pub ]]; then continue; fi
        if [ ! -f "$key" ]; then continue; fi
        
        ((keys_found++))
        local key_name
        key_name=$(basename "$key")
        info "Checking key: $key_name"
        
        # Check Encryption Type (Pareto: use strong encryption)
        if [[ "$key_name" == *"rsa"* ]]; then
             warn "  [RISK] Key uses RSA. Consider generating an ED25519 key (ssh-keygen -t ed25519)."
        elif [[ "$key_name" == *"dsa"* ]] || [[ "$key_name" == *"ecdsa"* ]]; then
             warn "  [RISK] Key uses legacy/weak encryption. Consider ED25519."
        else
             success "  [PASS] Key uses strong encryption."
        fi
        
        # Check Passphrase (Pareto: SSH keys require a password)
        # ssh-keygen -y -P "" -f <key> will succeed ONLY if there is no passphrase
        if ssh-keygen -y -P "" -f "$key" &>/dev/null; then
             warn "  [RISK] Key ($key_name) does NOT have a passphrase!"
        else
             success "  [PASS] Key ($key_name) requires a passphrase."
             ((keys_passed++))
        fi
    done
    
    if [ "$keys_found" -eq 0 ]; then
        info "No standard private keys found (id_*)."
    else
        info "$keys_passed/$keys_found keys are protected by a passphrase."
    fi
}

# ssh_render_sshd_config <src> <dest> <allow_user> <hostkey_dir>
# Renders the template: AllowUsers = the invoking user, HostKey lines
# only for host keys that exist. Fails (writing nothing usable) when
# the username is not a plain account name or no host key exists --
# installing either would lock the user out / stop sshd starting.
ssh_render_sshd_config() {
    local src="$1"
    local dest="$2"
    local allow_user="$3"
    local hostkey_dir="$4"

    case "$allow_user" in
        ""|*[!A-Za-z0-9._-]*)
            error "Refusing to render sshd_config: unsafe AllowUsers value '$allow_user'"
            return 1
            ;;
    esac

    local host_keys=""
    local key
    for key in "$hostkey_dir"/ssh_host_ed25519_key \
               "$hostkey_dir"/ssh_host_ecdsa_key \
               "$hostkey_dir"/ssh_host_rsa_key; do
        if [ -f "$key" ]; then
            host_keys="${host_keys}HostKey $key
"
        fi
    done
    if [ -z "$host_keys" ]; then
        error "No SSH host keys found in $hostkey_dir; enable Remote Login once so macOS generates them, then re-run."
        return 1
    fi

    BA_RENDER_USER="$allow_user" BA_RENDER_KEYS="$host_keys" \
    python3 - "$src" "$dest" <<'PYEOF'
import os
import sys

with open(sys.argv[1]) as handle:
    text = handle.read()
text = text.replace("__BA_HOST_KEYS__\n", os.environ["BA_RENDER_KEYS"])
text = text.replace("__BA_ALLOW_USER__", os.environ["BA_RENDER_USER"])
if "__BA_" in text:
    sys.exit("unrendered placeholder left in sshd_config")
with open(sys.argv[2], "w") as handle:
    handle.write(text)
PYEOF
}

# ssh_harden_sshd
# Renders, stages and validates the hardened config BEFORE installing
# it, backs up the current config, and auto-restores the backup if
# the installed config fails validation. The old flow copied a static
# config (AllowUsers sysadm proxy, nonexistent HostKey) over
# /etc/ssh/sshd_config and only validated afterwards, with no
# rollback -- a lockout.
# Overrides for tests: BA_SSHD_CONFIG_TARGET, BA_SSHD_HOSTKEY_DIR,
# BA_SSHD_BIN.
ssh_harden_sshd() {
    local target="${BA_SSHD_CONFIG_TARGET:-/etc/ssh/sshd_config}"
    local hostkey_dir="${BA_SSHD_HOSTKEY_DIR:-/etc/ssh}"
    local sshd_bin="${BA_SSHD_BIN:-/usr/sbin/sshd}"
    local allow_user="${SUDO_USER:-$USER}"

    warn "This will overwrite $target with a hardened version (AllowUsers $allow_user)."
    warn "Ensure you have physical access or an alternative way in if SSH fails."
    if ! ask_confirmation "Proceed with SSHD hardening?"; then
        return 0
    fi

    if [ ! -f "$SSHD_CONFIG_SRC" ]; then
        error "Source config not found at $SSHD_CONFIG_SRC"
        return 1
    fi

    local staged
    staged="$(mktemp "${TMPDIR:-/tmp}/ba-sshd_config.XXXXXX")" || return 1
    if ! ssh_render_sshd_config "$SSHD_CONFIG_SRC" "$staged" "$allow_user" "$hostkey_dir"; then
        rm -f "$staged"
        return 1
    fi

    start_sudo_keepalive # Use keepalive instead of re-exec to preserve flow

    # Validate the staged file before touching the live config.
    # sshd -t needs root to read host keys, hence execute_sudo.
    if ! execute_sudo "Validate staged sshd_config" "$sshd_bin" -t -f "$staged"; then
        error "Staged sshd_config failed validation; $target left unchanged."
        rm -f "$staged"
        return 1
    fi

    if [ -f "$target" ] && execute_sudo "Compare sshd_config" cmp -s "$staged" "$target"; then
        info "Config at $target is identical. Skipping update."
        rm -f "$staged"
        return 0
    fi

    local backup=""
    if [ -f "$target" ]; then
        backup="${target}.bak.$(date +%s)"
        if ! execute_sudo "Back up sshd_config" cp "$target" "$backup"; then
            error "Could not back up $target; aborting without changes."
            rm -f "$staged"
            return 1
        fi
        info "Backed up current config to $backup"
    fi

    if ! execute_sudo "Install sshd_config" cp "$staged" "$target"; then
        error "Install failed; restoring previous config."
        ssh_restore_sshd_config "$target" "$backup"
        rm -f "$staged"
        return 1
    fi
    rm -f "$staged"

    # Validate what is actually installed; auto-restore on failure.
    if ! execute_sudo "Validate installed sshd_config" "$sshd_bin" -t -f "$target"; then
        error "Installed sshd_config failed validation; restoring previous config."
        ssh_restore_sshd_config "$target" "$backup"
        return 1
    fi

    success "Configuration applied and validated (AllowUsers $allow_user)."
    info "You must restart Remote Login for changes to take effect:"
    info "  sudo launchctl stop com.openssh.sshd"
    info "  sudo launchctl start com.openssh.sshd"
    info "Or toggle 'Remote Login' in System Preferences."
}

# ssh_restore_sshd_config <target> <backup-or-empty>
ssh_restore_sshd_config() {
    local target="$1"
    local backup="$2"
    if [ -n "$backup" ]; then
        execute_sudo "Restore sshd_config backup" cp "$backup" "$target" \
            || error "ROLLBACK FAILED: restore $backup to $target manually before restarting Remote Login."
    else
        execute_sudo "Remove invalid sshd_config" rm -f "$target" \
            || error "ROLLBACK FAILED: remove $target manually before restarting Remote Login."
    fi
}

# ssh_harden_client
# Backs up and replaces ~/.ssh/config
ssh_harden_client() {
    warn "This will overwrite your personal SSH client config (~/.ssh/config)."
    if ! ask_confirmation "Proceed with SSH Client hardening?"; then
        return 0
    fi

    local ssh_dir="$HOME/.ssh"
    local target="$ssh_dir/config"
    local backup="$target.bak.$(date +%s)"

    if [ ! -d "$ssh_dir" ]; then
        mkdir -p "$ssh_dir"
        chmod 700 "$ssh_dir"
    fi

    # Use helper
    check_config_and_backup "$SSH_CONFIG_SRC" "$target"
    chmod 600 "$target"

    success "Client configuration applied to $target"
}

# ssh_hash_hosts
# Hashes known_hosts file
ssh_hash_hosts() {
    local hosts_file="$HOME/.ssh/known_hosts"
    if [ ! -f "$hosts_file" ]; then
        warn "No known_hosts file found at $hosts_file"
        return 0
    fi

    info "Hashing known_hosts file..."
    ssh-keygen -H -f "$hosts_file"
    rm "${hosts_file}.old" 2>/dev/null || true
    success "known_hosts hashed."
}
