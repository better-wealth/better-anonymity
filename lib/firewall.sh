#!/bin/bash

# lib/firewall.sh
# PF Hardware Firewall Management

filter_pf_blocklist() {
    # Security #9: remote lists are untrusted input destined for a root-owned
    # PF table file. Accept only strictly validated, globally routable IPv4
    # addresses / CIDRs (prefix >= 8, so a poisoned list cannot blackhole
    # large swaths of the Internet), and drop private/reserved/loopback/
    # link-local/CGNAT/multicast/documentation ranges. Anything else --
    # hostnames, shell/PF syntax, 999.1.1.1, leading-zero octets -- is dropped.
    awk '
        function valid_octet(o) {
            return (o ~ /^(0|[1-9][0-9]*)$/ && o + 0 <= 255)
        }
        function is_non_global(a, b) {
            if (a == 0 || a == 10 || a == 127) return 1
            if (a == 100 && b >= 64 && b <= 127) return 1
            if (a == 169 && b == 254) return 1
            if (a == 172 && b >= 16 && b <= 31) return 1
            if (a == 192 && (b == 0 || b == 88 || b == 168)) return 1
            if (a == 198 && (b == 18 || b == 19 || b == 51)) return 1
            if (a == 203 && b == 0) return 1
            if (a >= 224) return 1
            return 0
        }
        {
            line = $0
            sub(/\r$/, "", line)
            gsub(/^[ \t]+|[ \t]+$/, "", line)
            if (line == "" || line ~ /^#/) next
            n = split(line, parts, "/")
            if (n > 2) next
            if (n == 2) {
                if (parts[2] !~ /^(0|[1-9][0-9]*)$/) next
                prefix = parts[2] + 0
                if (prefix < 8 || prefix > 32) next
            }
            m = split(parts[1], oct, ".")
            if (m != 4) next
            ok = 1
            for (i = 1; i <= 4; i++) if (!valid_octet(oct[i])) ok = 0
            if (!ok) next
            if (is_non_global(oct[1] + 0, oct[2] + 0)) next
            print line
        }'
}

firewall_enable_blocklist() {
    info "Downloading and building PF blocklist..."

    local pf_dir="/etc/pf"
    local blocklist_file="$pf_dir/blocklist"
    # Security #9: private mktemp files (0600, O_EXCL), never predictable
    # /tmp/pf-threats.txt or /tmp/pf-blocklist.tmp paths that another local
    # user could pre-plant as symlinks and have root cp/pfctl consume.
    local temp_raw temp_threats temp_blocklist
    temp_raw=$(mktemp "${TMPDIR:-/tmp}/b-a-pf-raw.XXXXXX") || return 1
    temp_threats=$(mktemp "${TMPDIR:-/tmp}/b-a-pf-threats.XXXXXX") || { rm -f "$temp_raw"; return 1; }
    temp_blocklist=$(mktemp "${TMPDIR:-/tmp}/b-a-pf-blocklist.XXXXXX") || { rm -f "$temp_raw" "$temp_threats"; return 1; }

    execute_sudo "Create PF Directory" mkdir -p "$pf_dir"
    execute_sudo "Create PF Blocklist" touch "$blocklist_file"

    # Backup pf.conf if we haven't already
    if [ ! -f /etc/pf.conf.bak ]; then
        execute_sudo "Backup pf.conf" cp -p /etc/pf.conf /etc/pf.conf.bak
    fi

    # Download threat lists (HTTPS only, fail on HTTP errors, per-source so
    # one dead list does not silently truncate the rest).
    local url
    for url in \
        "https://pgl.yoyo.org/adservers/iplist.php?ipformat=&showintro=0&mimetype=plaintext" \
        "https://www.binarydefense.com/banlist.txt" \
        "https://rules.emergingthreats.net/blockrules/compromised-ips.txt" \
        "https://rules.emergingthreats.net/fwrules/emerging-Block-IPs.txt" \
        "https://raw.githubusercontent.com/firehol/blocklist-ipsets/master/firehol_level1.netset" \
        "https://raw.githubusercontent.com/firehol/blocklist-ipsets/master/firehol_level2.netset" \
        "https://raw.githubusercontent.com/firehol/blocklist-ipsets/master/firehol_level3.netset"; do
        if ! curl -fsS --proto '=https' --tlsv1.2 --max-time 60 "$url" >> "$temp_raw"; then
            warn "Failed to download threat list: $url"
        fi
    done

    filter_pf_blocklist < "$temp_raw" > "$temp_threats"
    rm -f "$temp_raw"

    sort -u "$temp_threats" > "$temp_blocklist"
    rm -f "$temp_threats"

    local total_threats
    total_threats=$(wc -l < "$temp_blocklist" | tr -d ' ')

    if [ "$total_threats" -eq 0 ]; then
        warn "Failed to download threat IPs (empty list). Aborting blocklist update."
        rm -f "$temp_blocklist"
        return 1
    fi
    info "Successfully compiled $total_threats unique threat IPs."

    # Deploy with final owner/mode in one step.
    execute_sudo "Deploy Blocklist File" install -m 644 -o root -g wheel "$temp_blocklist" "$blocklist_file"
    rm -f "$temp_blocklist"

    # Map the PF rules in pf.conf(5) section order:
    # tables before normalization (scrub-anchor), filter rules AFTER translation/anchors.
    if ! grep -q "table <blocklist> persist file" /etc/pf.conf; then
        info "Injecting PF hooks into /etc/pf.conf..."
        local tmp_pf
        tmp_pf=$(mktemp "${TMPDIR:-/tmp}/better-anonymity-pf.conf.XXXXXX") || return 1
        cp /etc/pf.conf "$tmp_pf"
        if grep -q '^scrub-anchor' "$tmp_pf"; then
            sed -i '' '/^scrub-anchor/i\
table <blocklist> persist file "/etc/pf/blocklist"\
' "$tmp_pf"
        else
            printf 'table <blocklist> persist file "/etc/pf/blocklist"\n%s\n' "$(cat "$tmp_pf")" > "$tmp_pf"
        fi
        printf '\nblock drop in quick from <blocklist>\n' >> "$tmp_pf"
        if [ -f "$blocklist_file" ] && command -v pfctl >/dev/null 2>&1 && ! pfctl -nf "$tmp_pf" >/dev/null 2>&1; then
            rm -f "$tmp_pf"
            error "Generated PF ruleset failed pfctl -nf syntax validation; /etc/pf.conf untouched."
            return 1
        fi
        execute_sudo "Install Validated PF Config" install -m 644 -o root -g wheel "$tmp_pf" /etc/pf.conf
        rm -f "$tmp_pf"
    fi

    # Enable and load PF
    execute_sudo "Enable PF Firewall" pfctl -e || true
    if ! execute_sudo "Load PF Ruleset" pfctl -f /etc/pf.conf; then
        error "Failed to load PF ruleset (pfctl -f /etc/pf.conf)."
        return 1
    fi

    # Track state for uninstallation
    save_state_var "STATE_PF_BLOCKLIST" "enabled"

    local active_rules
    active_rules=$(sudo pfctl -t blocklist -T show 2>/dev/null | wc -l | tr -d ' ')
    success "Hardware Firewall active! Blocking $active_rules malicious IPs at the kernel level."
}

firewall_disable_blocklist() {
    info "Disabling PF blocklist..."

    local blocklist_file="/etc/pf/blocklist"

    # Stage /etc/pf.conf edits in a private temp file and validate before installing
    if grep -q "table <blocklist> persist file" /etc/pf.conf 2>/dev/null; then
        local tmp_pf
        tmp_pf=$(mktemp "${TMPDIR:-/tmp}/better-anonymity-pf.conf.XXXXXX") || return 1
        cp /etc/pf.conf "$tmp_pf"
        sed -i '' '/table <blocklist> persist file "\/etc\/pf\/blocklist"/d' "$tmp_pf"
        sed -i '' '/block drop in quick from <blocklist>/d' "$tmp_pf"
        if [ -f "$blocklist_file" ] && command -v pfctl >/dev/null 2>&1 && ! pfctl -nf "$tmp_pf" >/dev/null 2>&1; then
            rm -f "$tmp_pf"
            error "Cleaned PF ruleset failed pfctl -nf syntax validation; /etc/pf.conf untouched."
            return 1
        fi
        if ! execute_sudo "Install Validated PF Config" install -m 644 -o root -g wheel "$tmp_pf" /etc/pf.conf; then
            rm -f "$tmp_pf"
            error "Failed to install updated /etc/pf.conf."
            return 1
        fi
        rm -f "$tmp_pf"
    fi

    if ! execute_sudo "Flush PF Ruleset" pfctl -f /etc/pf.conf; then
        error "Failed to flush PF ruleset (pfctl -f /etc/pf.conf)."
        return 1
    fi

    if [ -f "$blocklist_file" ]; then
        execute_sudo "Remove Blocklist File" rm -f "$blocklist_file"
    fi

    save_state_var "STATE_PF_BLOCKLIST" "__MISSING__"
    success "Hardware Firewall blocklist removed."
}
