# Releasing to PyPI and GHCR

Nothing is published until a GitHub release is created. Checked on
24 December 2026:

| Check | Result |
| --- | --- |
| Name on PyPI | `neuron-doctor` is free on pypi.org and test.pypi.org (also `neuron_doctor` and `neurondoctor`). A pending publisher does not reserve it; the first upload does. |
| Package build | sdist and wheel build with no warnings; `twine check` passes. The licence is given as an SPDX expression (`MIT`). |
| Clean install | In a new virtual environment, the wheel with `[mcp,web,alerts,metrics]` installs; `neuron-doctor --help`, the MCP server and the web app load. The base install needs only PyYAML, Typer and Rich. |
| Dependencies | Python 3.11 or newer. The chain reader (`[chain]`) pins `bittensor==11.3.17`, the version the collector runs; the server image installs it on every build. |
| Docker image | Built by CI on every push (`docker build`, then `--help`). |
| Workflow | `.github/workflows/release.yml`: tests, a check that the tag matches the version, then PyPI by trusted publishing (no token) and the image to `ghcr.io/kemevo/neuron-doctor`. |

## One-time steps for the repository owner

PyPI (trusted publishing, no API token):

1. Sign in to pypi.org with the account that should own the project, with
   two-factor sign-in on.
2. Account settings, Publishing, "Add a new pending publisher": PyPI project
   name `neuron-doctor`, owner `kemevo`, repository `Neuron-Doctor`, workflow
   `release.yml`, environment `pypi`.
3. Recommended: on GitHub, repository Settings, Environments, `pypi`, add
   yourself as a required reviewer, so every PyPI upload waits for your
   approval. (The environment is created by the first run if it does not
   exist.)

GitHub Container Registry: no account or token is needed; the workflow uses
the repository's own token with `packages: write`. After the first image is
pushed, open the package on GitHub (Packages, `neuron-doctor`), link it to the
repository and set it to public if anyone should pull it without signing in.

## Making a release

1. Set `version` in `pyproject.toml` (for example `0.1.0`) and push.
2. Create a GitHub release with the tag `v0.1.0`.
3. The workflow tests, then publishes. A PyPI version cannot be uploaded
   twice: a fix needs a new version number.

After that, `uvx neuron-doctor ask <hotkey>` and
`docker run --rm ghcr.io/kemevo/neuron-doctor ask <hotkey>` work as in
[install.md](install.md).
