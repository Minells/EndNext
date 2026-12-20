# Releasing EndNext

The [release workflow](../.github/workflows/release.yml) publishes to PyPI with
[Trusted Publishing](https://docs.pypi.org/trusted-publishers/). No API token is
stored in the repository or in GitHub secrets: PyPI accepts an upload only from
this repository's `release.yml` running in the `pypi` environment.

## One-time setup

1. On PyPI, open **Your account → Publishing** and add a pending publisher for
   GitHub with project name `endnext`, owner `Minells`, repository `EndNext`,
   workflow `release.yml` and environment `pypi`.
2. On TestPyPI, add the same pending publisher with environment `testpypi`.
3. In the GitHub repository, open **Settings → Environments** and create the
   environments `pypi` and `testpypi`. Add the maintainer as a required
   reviewer and limit deployments to the `main` branch and `v*` tags.

## Rehearse on TestPyPI

Run **Actions → Release → Run workflow** on `main`. The workflow builds the
distributions, installs the wheel in a clean environment, and uploads to
TestPyPI after the `testpypi` environment is approved. A version uploaded to
TestPyPI cannot be uploaded there again, so rehearse each version only once.

## Publish a release

1. Set `version` in `pyproject.toml` and move the CHANGELOG entries under that
   version. Merge the change into `main` and wait for Main CI to pass.
2. Create a GitHub release with tag `v<version>` on `main`, for example:

   ```sh
   gh release create v1.0.0 --repo Minells/EndNext --target main \
     --title "EndNext 1.0.0" --notes-file notes.md
   ```

3. Approve the `pypi` deployment in the workflow run.

The workflow stops if the tag does not match the package version or is not on
`main`. After the upload to PyPI it attaches the wheel, the source distribution
and `SHA256SUMS` to the release.

A version published on PyPI cannot be replaced, even after deletion. If a
release is wrong, publish a new patch version.
