# Releasing

Releases are driven by a version tag. Pushing a `v*` tag runs
`.github/workflows/release.yml`, which:

1. **Verifies version consistency** — the tag, `VERSION`,
   `setup.cfg`, and `src/better_anonymity/__init__.py`
   (`__version__`) must all agree, or the release stops.
2. **Builds** the sdist and wheel and checks the wheel actually
   contains `better_anonymity/VERSION`.
3. **Creates the GitHub release** for the tag with the built
   distributions attached. (The CIS/DISA reference-PDF bundle
   described in [REFERENCE.md](REFERENCE.md) is attached to the
   release manually by the integrator; it is not in the git tree.)
4. **Publishes to PyPI** using the `PYPI_API_TOKEN` repository
   secret (see [PUBLISHING.md](PUBLISHING.md)). If that secret is
   not configured, this step fails and the PyPI upload must be done
   manually — the workflow does not fake success.

## Cutting a release

1. Bump `VERSION`, `setup.cfg`, and
   `src/better_anonymity/__init__.py` to the same new version.
2. Commit, then tag and push:

   ```bash
   git tag v1.1.0
   git push origin v1.1.0
   ```

3. Watch the Release workflow; fix and re-tag if the version check
   fails (do not move a published tag).

## Homebrew tap formula update (manual)

Updating the tap is **not automated**: it needs write access to a
second repository (the `better-wealth` Homebrew tap), and no
cross-repository token is configured for CI. Do not add a fake
automation step; either configure a scoped `HOMEBREW_TAP_TOKEN`
secret and a real cross-repo step, or update manually:

1. After the GitHub release exists, download the tag tarball and
   hash it:

   ```bash
   curl -L -o better-anonymity.tar.gz \
     https://github.com/better-wealth/better-anonymity/archive/refs/tags/v1.1.0.tar.gz
   shasum -a 256 better-anonymity.tar.gz
   ```

2. In this repo, update `Formula/better-anonymity.rb`: set `url` to
   the new tag tarball and `sha256` to the hash above. Keep
   `homepage` as `https://github.com/better-wealth/better-anonymity`.
   CI verifies the committed formula (it must not be overwritten by
   CI to hide breakage).
3. Copy the updated formula into the tap repository
   (`Formula/better-anonymity.rb` in the tap) and open a PR there.
4. Verify: `brew update && brew install better-wealth/better-anonymity/better-anonymity`
   (adjust the tap name to the actual tap repository), then
   `better-anonymity --version`.
