#!/bin/bash

# lib/vault.sh
# GPG-based Password Vault (Simple, Symmetrical by default)

VAULT_DIR="${VAULT_DIR:-$HOME/.better-anonymity/vault}"

# Security #9: secret names become file paths. Allow only a single safe
# path component -- no "/", no "..", no leading dot/dash -- so a name like
# "../../.ssh/authorized_keys" can never escape the vault directory.
vault_validate_name() {
    local name="$1"
    if [[ ! "$name" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || [[ "$name" == *".."* ]]; then
        error "Invalid secret name: $name (use letters, digits, '.', '_' or '-'; no path separators)"
        return 1
    fi
    return 0
}

vault_init() {
    if [ -L "$VAULT_DIR" ]; then
        error "Refusing to use vault: $VAULT_DIR is a symlink."
        return 1
    fi
    if [ ! -d "$VAULT_DIR" ]; then
        info "Initializing Vault at $VAULT_DIR..."
        mkdir -p "$VAULT_DIR"
        chmod 700 "$VAULT_DIR"
        success "Vault initialized."
    else
        chmod 700 "$VAULT_DIR" 2>/dev/null || true
        info "Vault already exists at $VAULT_DIR."
    fi
}

vault_write() {
    local name="$1"
    if [ -z "$name" ]; then
        error "No name provided."
        return 1
    fi
    vault_validate_name "$name" || return 1

    vault_init || return 1

    local target_file="$VAULT_DIR/${name}.gpg"
    if [ -L "$target_file" ]; then
        error "Refusing to write through symlink: $target_file"
        return 1
    fi
    if [ -f "$target_file" ]; then
        if ! ask_confirmation "Secret exists. Overwrite?"; then
            return 0
        fi
    fi
    
    local password=""
    if ask_confirmation "Generate a secure password?"; then
        # Use existing utils if sourced, simplistic fallback if not
        # Use existing utils if sourced, simplistic fallback if not
        # We request 6 words for high entropy (~77 bits with EFF short list)
        if type generate_password >/dev/null 2>&1; then
             password=$(generate_password 6)
        fi
        
        # Fallback if generate_password failed (empty) or wasn't found
        if [ -z "$password" ]; then
             # Failover simple generator (32 bytes = 256 bits approx)
             password=$(openssl rand -base64 32)
        fi
        
        local copy_cmd="${PBCOPY_CMD:-pbcopy}"
        if command -v "$copy_cmd" >/dev/null 2>&1; then
             echo -n "$password" | "$copy_cmd"
             info "Generated password copied to clipboard."
        else
             # Fallback only if no clipboard (e.g. strict headless)
             if ask_confirmation "Clipboard unavailable. Display generated password on screen?"; then
                warn "Warning: Password will be visible in terminal scrollback."
                echo "Generated Password: $password"
             else
                warn "Password generated but hidden."
                warn "You can view it after encryption via 'vault read $name'."
             fi
        fi
    else
        echo -n "Enter Password: "
        read -rs password
        echo
        echo -n "Confirm Password: "
        read -rs confirm
        echo
        if [ "$password" != "$confirm" ]; then
            error "Passwords do not match."
            return 1
        fi
    fi
    
    info "Encrypting..."
    # Symmetric encryption by default.
    # --armor for text output, --output to file
    echo "$password" | gpg --symmetric --armor --output "$target_file"
    
    if [ $? -eq 0 ]; then
        chmod 600 "$target_file"
        success "Secret '$name' saved."
    else
        error "Encryption failed."
        return 1
    fi
}

vault_read() {
    local name="$1"
    if [ -z "$name" ]; then
        error "No name provided."
        return 1
    fi
    vault_validate_name "$name" || return 1

    local target_file="$VAULT_DIR/${name}.gpg"
    if [ -L "$target_file" ]; then
        error "Refusing to read through symlink: $target_file"
        return 1
    fi
    if [ ! -f "$target_file" ]; then
        error "Secret not found: $name"
        return 1
    fi
    
    info "Decrypting '$name'..."
    local decrypted
    decrypted=$(gpg --decrypt --quiet "$target_file")
    
    if [ $? -eq 0 ]; then
        echo "--- SECRET START ---"
        echo "$decrypted"
        echo "--- SECRET END ---"
        
        # Clipboard support if available (pbcopy on Mac)
        local copy_cmd="${PBCOPY_CMD:-pbcopy}"
        if command -v "$copy_cmd" >/dev/null 2>&1; then
            echo -n "$decrypted" | "$copy_cmd"
            info "Secret copied to clipboard (clearing in 15s)..."
            (sleep 15 && echo -n "" | "$copy_cmd") &
        fi
    else
        error "Decryption failed."
        return 1
    fi
}

vault_list() {
    vault_init || return 1
    info "Vault Contents:"
    local entry
    for entry in "$VAULT_DIR"/*.gpg; do
        [ -f "$entry" ] && [ ! -L "$entry" ] || continue
        basename "$entry" .gpg
    done
}
