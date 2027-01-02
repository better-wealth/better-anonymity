# better-anonymity

## MacOS Security, Privacy & Anonymity Tools

This repository contains scripts and configuration files to automate the hardening of MacOS (Intel and Apple Silicon). It aims to enhance security, privacy, and anonymity by applying best practices inspired by the [drduh/macOS-Security-and-Privacy-Guide](https://github.com/drduh/macOS-Security-and-Privacy-Guide) and [privacy.sexy](https://privacy.sexy).

### Credits & Influences

A significant portion of the aggressive privacy tuning and "Privacy Over Security" configurations found within this toolkit's macOS hardening logic is directly influenced by and adapted from the excellent work over at **[privacy.sexy](https://github.com/undergroundwires/privacy.sexy)** by undergroundwires. We highly recommend checking out their project for comprehensive cross-platform privacy scripts.

### Command Aliases

When you run `better-anonymity install` (or "Install CLI Aliases"), the following shortcuts are added to your shell (`~/.zshrc`):

| Alias | Equivalent Command | Description |
| :--- | :--- | :--- |
| `torify` | `export ALL_PROXY=...` | Enables Tor SOCKS5 proxy for current shell session |
| `untorify` | `unset ALL_PROXY` | Disables Tor proxy for current shell session |
| `tor-run <cmd>` | `env ALL_PROXY=... <cmd>` | Runs a single command through Tor (e.g., `tor-run curl ifconfig.me`) |
| `stay-connected` | `b-a captive monitor` | Monitoring tool for flaky Wi-Fi / Captive Portals |
| `i2pify` | `export http_proxy=...` | Enables I2P HTTP proxy for current shell session |

Supported on Intel and Apple Silicon Macs; CI runs on both
architectures (see `.github/workflows/ci.yml`). The CIS/DISA
reference benchmarks behind the hardening guidance are macOS 12-era
— see [docs/REFERENCE.md](docs/REFERENCE.md) before applying them
verbatim on current macOS.

## Disclaimer

**USE AT YOUR OWN RISK.**

These scripts modify system settings, network configurations, and application preferences. While every effort has been made to ensure safety, applying these settings may break functionality (e.g., Handoff, AirDrop, certain iCloud features).

* **Always backup your data before running these scripts.**
* Review the scripts before execution to understand what changes will be applied.
* It is recommended to test in a Virtual Machine first.

## Features

* **OS Hardening**: Disables telemetry, enables firewall with hardware-level IP blocklists (`pfctl`), configures secure boot requirements.
* **Network Privacy**: DNS configuration, Privoxy setup for local proxying, Boot-persistent MAC Spoofing via event-driven LaunchDaemons.
* **Browser Hardening**: Automated surgical `user.js` injection for Firefox/LibreWolf privacy.
* **Anonymity & Routing**: Tor and I2P setup, unprivileged multi-instance Tor pools with exit-node/tier policies & PAC generation (`b-a multitor`), Snowflake/meek_lite pluggable transport discovery (`b-a transports`), and pre-takeover network snapshot/restore (`b-a net-snapshot`).
* **UX**: Automatic Sudo Keep-Alive to minimize password prompts during setup.

## Installation

Choose your preferred installation method:

### Option 1: Homebrew (Recommended)

Install directly using our custom Homebrew tap:

```bash
brew tap better-wealth/better-anonymity
brew install better-anonymity
```

### Option 2: Pip (Python)

You can install the highly accessible Python wrapper directly from PyPI. This will automatically install dependencies and place the CLI in your `$PATH`.

```bash
pip install better-anonymity
```

*Note: On newer macOS versions, you might encounter an "externally-managed-environment" error. If so, we recommend using `pipx install better-anonymity`.*

### Option 3: Install from Source

If you prefer to run the raw Bash scripts or want to contribute to the codebase, clone the repository directly:

```bash
git clone https://github.com/better-wealth/better-anonymity.git
cd better-anonymity
```

Then, manually install the global aliases (`b-a`):

```bash
./bin/better-anonymity install
```

## Configuration

`config/settings.json` controls which hardening modules run. If a
module is `false`, the hardening script bypasses that component
without prompting.

### Safer defaults (behavior change in 1.1.0)

As of **1.1.0**, four disruptive modules are **off by default** —
they break common setups (IPv6-only networks, hostname-based
services, guest access, sudo configuration) and must now be opted
into explicitly, either by setting them to `true` in
`config/settings.json` or by choosing a more aggressive profile
(see Profiles below):

| Setting | Default before 1.1.0 | Default from 1.1.0 |
| :--- | :--- | :--- |
| `disable_ipv6` | `true` | `false` |
| `anonymize_hostname` | `true` | `false` |
| `remove_guest` | `true` | `false` |
| `secure_sudoers` | `true` | `false` |

The shipped default configuration is:

```json
{
    "hardening": {
        "update_system": true,
        "enable_firewall": true,
        "disable_analytics": true,
        "configure_privacy": true,
        "secure_screen": true,
        "harden_finder": true,
        "anonymize_hostname": false,
        "ensure_filevault": true,
        "ensure_lockdown": false,
        "secure_homebrew": true,
        "disable_bonjour": true,
        "secure_sudoers": false,
        "set_umask": true,
        "disable_captive_portal": true,
        "manage_updates": true,
        "enable_library_validation": true,
        "enable_quarantine": true,
        "remove_guest": false,
        "secure_terminals": true,
        "secure_sleep": true,
        "disable_ipv6": false
    }
}
```

### Profiles

Profiles select a preset baseline instead of hand-editing every
toggle:

* **`balanced`** (default) — the safer defaults above; least
  breakage for everyday use.
* **`aggressive`** — additionally opts into the disruptive modules
  (`disable_ipv6`, `anonymize_hostname`, `remove_guest`,
  `secure_sudoers`).
* **`lockdown`** — the most restrictive baseline, for machines
  where breakage of convenience features is acceptable.

```bash
b-a harden --profile balanced
b-a harden --profile aggressive
b-a harden --profile lockdown
```

### Dry run and audit

Preview before you apply, and inspect without changing anything:

```bash
b-a harden --dry-run   # Print the changes harden would make; change nothing
b-a audit              # Read-only audit of current settings against the baseline
```

`--dry-run` makes no changes to the system. `audit` only reports;
it never applies fixes.

## Quick Start (Recommended)

1. **First Run Setup**: Launch the interactive wizard to apply the security baseline.

    ```bash
    better-anonymity setup
    ```

    The wizard (and `auto`, and the menu's Misc Hardening) honors
    the same profile gating as `harden`: the balanced safer
    defaults apply unless you explicitly opt in with
    `--profile aggressive` or `--profile lockdown`.

2. **Check Your Score**: Analyze your system's current privacy/anonymity status.

    ```bash
    better-anonymity diagnose
    ```

3. **Interactive Menu**: Explore all features via the dashboard.

    ```bash
    better-anon
    ```

## Usage

You can use the interactive menu or individual commands. CLI aliases `better-anonymity`, `better-anon`, and `b-a` are interchangeable.

### Common Commands

* **Diagnosis**:

  ```bash
  b-a diagnose
  b-a --version
  ```

* **Explaining Commands**:
  Use the `--explain` flag with any command to see what it does without running it.

  ```bash
  b-a setup --explain
  b-a network-anon --explain
  ```

* **Hardening**:

  ```bash
  b-a harden    # Apply macOS hardening (balanced profile by default)
  b-a harden --dry-run            # Preview hardening changes, apply nothing
  b-a harden --profile aggressive # Opt into disruptive modules
  b-a audit     # Read-only audit against the baseline
  b-a ssh       # SSH Hardening menu
  ```

* **Tools**:

  ```bash
  b-a tor install
  b-a routing --help        # System-wide Tor routing, PF rules & config validation
  b-a multitor --help       # Unprivileged multi-Tor pools, routing policies & PAC
  b-a transports            # Discover Snowflake / meek_lite / obfs4 pluggable transports
  b-a net-snapshot status   # Pre-takeover macOS network snapshot & restore
  b-a install signal
  b-a dns quad9
  b-a network-open          # Restore network defaults
  b-a network-anon          # Enable all anonymity services
  b-a captive monitor       # Launch connectivity monitor
  ```

### Updates

Keep your installation current:

```bash
b-a check-update    # Check if updates are available
b-a update          # Auto-upgrades via Brew, Pip, or Git natively
b-a test            # Run unit tests
```

### Uninstallation & Restore

To remove the CLI aliases (`b-a`, `better-anon`) from your system:

```bash
better-anonymity uninstall
```

**New**: You will be prompted to:

1. **Restore System State**: Revert Hostname, DNS, and Firewall to their original values (captured during setup).
2. **Uninstall Tools**: Automatically remove tools installed by `better-anonymity` (e.g., Tor, Privoxy).
3. **Scrub Environment**: Remove the `~/.better-anonymity` cache and dynamically wipe the convenience alias blocks from your `~/.zshrc`.

*Note: Manual verification is recommended after uninstallation to ensure all desired changes are reverted.*

### Documentation

Full index: [docs/README.md](docs/README.md)

* **[Secure Backup](docs/BACKUP.md)**
* **[Browser Hardening (Firefox)](docs/BROWSER.md)**
* **[Command Reference](docs/COMMANDS.md)**
* **[Firefox Hardening (Arkenfox)](docs/FIREFOX.md)**
* **[GPG](docs/GPG.md)**
* **[I2P](docs/I2P.md)**
* **[Secure Messengers](docs/MESSENGERS.md)**
* **[Metadata & Artifact Cleanup](docs/METADATA.md)**
* **[Miscellaneous Hardening](docs/MISC.md)**
* **[Network Privacy](docs/NETWORK.md)**
* **[OnionShare](docs/ONIONSHARE.md)**
* **[OS Hardening](docs/OS_HARDENING.md)**
* **[Passwords, Passkeys & Generator](docs/PASSWORDS.md)**
* **[Privoxy](docs/PRIVOXY.md)**
* **[Publishing to PyPI](docs/PUBLISHING.md)**
* **[Reference Material (CIS/DISA PDFs)](docs/REFERENCE.md)**
* **[Releasing](docs/RELEASING.md)**
* **[SSH Security](docs/SSH.md)**
* **[Tor Browser](docs/TOR.md)**
* **[Tor Service & System Proxy](docs/TOR_SERVICE.md)**
* **[Usage Guide](docs/USAGE.md)**
* **[Wi-Fi Security & Privacy](docs/WIFI.md)**
* **[Workflows](docs/WORKFLOWS.md)**

### Shell Completions

To enable **zsh** completions (tab-autocomplete), add the following to your `.zshrc`:

```bash
# Add better-anonymity completions to fpath
echo 'fpath=(/path/to/better-anonymity/completions $fpath)' >> ~/.zshrc
echo 'autoload -Uz compinit && compinit' >> ~/.zshrc
```

## License

MIT
