# Publishing to PyPI

Normal releases publish to PyPI automatically from the tag-driven
Release workflow — see [RELEASING.md](RELEASING.md). This page
covers the PyPI credential setup and the manual fallback.

## Credential setup (one-time)

The Release workflow publishes with
`pypa/gh-action-pypi-publish`. Either credential path works:

**Preferred — Trusted Publishing (no stored secret):** on PyPI,
project `better-anonymity` -> Settings -> Publishing -> add a
GitHub publisher: owner `better-wealth`, repository
`better-anonymity`, workflow `release.yml`, environment (blank).
The workflow already requests `id-token: write`.

**Or — API token secret:**

1. Create an API token at [pypi.org](https://pypi.org/) (Account
   Settings -> API tokens), scoped to `better-anonymity`.
2. In GitHub: repository Settings -> Secrets and variables ->
   Actions -> New repository secret named `PYPI_API_TOKEN`.

Until one of these is configured the publish step fails loudly
(the GitHub release still completes). As of v1.1.0 neither was in
place, which is why PyPI stayed on 1.0.4.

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
