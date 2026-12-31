# Publishing to PyPI

Normal releases publish to PyPI automatically from the tag-driven
Release workflow — see [RELEASING.md](RELEASING.md). This page
covers the PyPI credential setup and the manual fallback.

## Credential setup (one-time)

The Release workflow uploads with Twine using the
`PYPI_API_TOKEN` repository secret:

1. Create an API token at [pypi.org](https://pypi.org/) (Account
   Settings -> API tokens), scoped to `better-anonymity` if the
   project exists.
2. In GitHub: repository Settings -> Secrets and variables ->
   Actions -> New repository secret named `PYPI_API_TOKEN`.

(Alternatively, configure PyPI Trusted Publishing for this repo and
the `release.yml` workflow, then drop the token; until that is
configured, the token secret above is required and the publish step
will fail without it.)

## Manual fallback

```bash
pip install build twine
python3 -m build
twine check dist/*
twine upload dist/*   # username __token__, password = PyPI API token
```

Before uploading, confirm `VERSION`, `setup.cfg`, and
`src/better_anonymity/__init__.py` agree, and that the wheel
contains `better_anonymity/VERSION`.
