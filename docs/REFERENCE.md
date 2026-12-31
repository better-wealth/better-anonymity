# Reference Material

The third-party reference PDFs that used to live in `docs/reference/`
(~24 MB) have been removed from the git tree to keep clones small.
They will be published as a **release asset** (a reference bundle
attached to a GitHub release of
[better-wealth/better-anonymity](https://github.com/better-wealth/better-anonymity/releases));
the release itself is created by the integrator, so until that asset
exists, obtain these documents from their original publishers
(CIS Benchmarks / DISA STIG) rather than from this repository.
No git history was rewritten: the PDFs remain reachable in history
before the removal commit.

## Removed files

- `CIS_AWS_End_User_Compute_Services_Benchmark_v1.0.0.pdf`
- `CIS_Amazon_Web_Services_Foundations_Benchmark_v1.5.0.pdf`
- `CIS_Amazon_Web_Services_Three-tier_Web_Architecture_Benchmark_v1.0.0.pdf`
- `CIS_Apple_macOS_12.0_Monterey_Benchmark_v1.1.0.pdf`
- `CIS_Docker_Benchmark_v1.4.0_PDF.pdf`
- `CIS_Mozilla_Firefox_38_ESR_Benchmark_v1.0.0.pdf`
- `DISA-STIG.pdf`
- `U_Apple_macOS_12_V1R3_Overview.pdf`
- `U_Readme_SRG_and_STIG.pdf`
- `cis_lvl1.pdf`
- `cis_lvl2.pdf`
- `cisv8.pdf`
- `cnssi-1253.pdf`

## Currency warning

The Apple benchmarks in this set are **macOS 12 (Monterey)-era**
(CIS Apple macOS 12.0 Monterey Benchmark v1.1.0; DISA Apple macOS 12
STIG V1R3). They are historical reference only: settings, paths, and
tools have changed in later macOS releases — for example, Apple's
private `airport` CLI was removed in macOS 14.4 — so do not apply
macOS 12 guidance verbatim on current macOS. Prefer the current CIS
Benchmark / DISA STIG for your macOS version.

The two long-form guides kept in `docs/reference/` (`README.md`,
the drduh macOS Security and Privacy Guide, and `guide.md`, the
Hitchhiker's Guide to Online Anonymity) are third-party works under
their own licenses; check them for currency before following them.
