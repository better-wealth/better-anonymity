# Releasing

Releases are driven by a version tag. Pushing a `v*` tag runs
`.github/workflows/release.yml`, which:

1. **Verifies version consistency** — the tag, `VERSION`,
   `setup.cfg`, and `src/better_anonymity/__init__.py`
   (`__version__`) must all agree, or the release stops.
2. **Builds** the sdist and wheel and checks the wheel actually
   contains `better_anonymity/VERSION`.
3. **Creates or updates the GitHub release** for the tag with the
   built distributions attached. Idempotent: if the release already
   exists (the v1.1.0 failure mode — pre-created empty, then
   `gh release create` failed and PyPI was skipped), assets are
   uploaded to it with `--clobber` instead of failing.
4. **Publishes to PyPI** via Trusted Publishing (OIDC) when
   configured, or the `PYPI_API_TOKEN` repository secret when set
   (see [PUBLISHING.md](PUBLISHING.md)); `skip-existing` makes
   re-runs safe. If neither credential path is configured, this
   step fails loudly — the workflow does not fake success, and the
   GitHub release is already complete at that point.

To repair a half-finished release, re-run the workflow manually
(Actions → Release → Run workflow) with the existing tag; every
step is idempotent.

## Cutting a release

1. Bump `VERSION`, `setup.cfg`, and
   `src/better_anonymity/__init__.py` to the same new version.
2. Commit, then tag and push:

   ```bash
   git tag v1.1.1
   git push origin v1.1.1
   ```

3. Watch the Release workflow; fix and re-tag if the version check
   fails (do not move a published tag).

## Homebrew tap formula update (manual)

Updating the tap is **not automated**: it needs write access to a
second repository — the tap is
`better-wealth/homebrew-better-anonymity` (the old personal tap,
`johnpatrickroach/homebrew-better-anonymity`, is archived) — and
no cross-repository token is
configured for CI. The tap formula must be a **byte-copy** of this
repo's `Formula/better-anonymity.rb`; CI enforces that once the
formula version equals `VERSION` (the tap once diverged and shipped
an incomplete bin/lib-only layout). Do not add a fake
automation step; either configure a scoped `HOMEBREW_TAP_TOKEN`
secret and a real cross-repo step, or update manually:

1. After the GitHub release exists, download the tag tarball and
   hash it:

   ```bash
   curl -L -o better-anonymity.tar.gz \
     https://github.com/better-wealth/better-anonymity/archive/refs/tags/v1.1.1.tar.gz
   shasum -a 256 better-anonymity.tar.gz
   ```

2. In this repo, update `Formula/better-anonymity.rb`: set `url` to
   the new tag tarball, `sha256` to the hash above, and `version`
   to the new version. Keep `homepage` as
   `https://github.com/better-wealth/better-anonymity`. CI verifies
   the committed formula (it must not be overwritten by CI to hide
   breakage) and byte-compares it against the tap.
3. Copy the updated formula byte-for-byte into the tap repository
   (`Formula/better-anonymity.rb` in
   `better-wealth/homebrew-better-anonymity`).
4. Verify: `brew update && brew install better-wealth/better-anonymity/better-anonymity`,
   then `better-anonymity --version` and
   `better-anonymity generate-password`.
