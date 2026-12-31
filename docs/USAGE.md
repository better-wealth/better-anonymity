# Usage Guide
## Getting Started

First, install the global CLI aliases for ease of use:

```bash
./bin/better-anonymity install
```

You can now use any of the following commands:
*   `better-anonymity`
*   `better-anon`
*   `b-a`

## Quick Start
Run the setup wizard to apply a security baseline:
```bash
b-a setup
```

## Interactive Mode
Simply run the command without arguments to start the menu:
```bash
b-a
```

## Command Reference

### System Diagnosis
Check your system's current security, privacy, and anonymity score.
```bash
b-a diagnose
```

### OS Hardening
Apply macOS security settings (Firewall, Analytics, etc).
```bash
b-a harden
```
- **Note**: This may require sudo credentials.
- Since 1.1.0 the disruptive modules `disable_ipv6`,
  `anonymize_hostname`, `remove_guest`, and `secure_sudoers` are
  **off by default** (safer defaults). Opt in per-setting in
  `config/settings.json` or via a profile:
  `b-a harden --profile aggressive` (or `lockdown` for the most
  restrictive baseline; `balanced` is the default).
- Preview first with `b-a harden --dry-run` (changes nothing), and
  inspect the current state read-only with `b-a audit`.

### System Cleanup
Perform aggressive cleanup of metadata, logs, and browser history.
```bash
b-a cleanup
```
- **Covers**: QuickLook, Finder, Browsers (Chrome/Safari), Quarantine Events, Memory.

### Network & DNS
Configure encrypted DNS providers.
```bash
b-a dns localhost   # Set DNS to Localhost (127.0.0.1) [Recommended if running DNSCrypt/Tor]
b-a dns quad9       # Set DNS to Quad9 (9.9.9.9)
b-a dns mullvad     # Set DNS to Mullvad
b-a dns cloudflare  # Set DNS to Cloudflare
b-a dns cloudflare  # Set DNS to Cloudflare
```

### Network Toggles
Quickly switch between open and anonymous networking modes.
```bash
b-a network-anon    # Enable Anonymity Mode
                    # - Starts: DNSCrypt, Privoxy, Tor, I2P (if installed)
                    # - Sets: Localhost DNS, HTTP/HTTPS Proxy (Privoxy), SOCKS Proxy (Tor)

b-a network-open    # Restore Open Mode
                    # - Stops: DNSCrypt, Privoxy, Tor
                    # - Clears: All proxy settings (Direct connection)
                    # - Resets: DNS to system default (DHCP)
```

### Tool Installation
Install and manage privacy tools via Homebrew.
```bash
b-a install tor      # Install Tor & Torsocks
b-a install i2p      # Install I2P
b-a install gpg      # Install GPG & Pinentry
b-a install signal   # Install Signal Desktop
```

### Global Config
Update the tool or run daily checks.
```bash
b-a update           # Git pull latest version
b-a check-update     # Check for updates
b-a daily            # Run daily health checks
b-a uninstall        # Remove CLI aliases
```

## Browser Hardening
The file `config/firefox/user.js` contains settings to harden Firefox.
1. Locate your Firefox profile folder (usually in `~/Library/Application Support/Firefox/Profiles/xxxx.default`).
2. Copy `config/firefox/user.js` to that folder.
3. Restart Firefox.

## Backup & Recovery
Always backup your data before running these scripts. While many settings can be reversed via System Preferences, some `defaults write` commands may require manual reversion.
