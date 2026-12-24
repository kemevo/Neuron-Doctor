# Installing Neuron Doctor

Three ways, from nothing to install to running your own collector.

## 1. Ask the live site

`neuron-doctor ask` and `neuron-doctor mcp` answer from the public site's API
when there is no database on the machine. They make read-only HTTPS requests to
it and nothing else; no wallet, key or chain connection is involved.

| What | Today (from GitHub) | After a PyPI release |
| --- | --- | --- |
| Diagnose a hotkey | `uvx --from git+https://github.com/kemevo/Neuron-Doctor neuron-doctor ask <hotkey>` | `uvx neuron-doctor ask <hotkey>` |
| MCP server | `uvx --from "neuron-doctor[mcp] @ git+https://github.com/kemevo/Neuron-Doctor" neuron-doctor mcp` | `uvx --from "neuron-doctor[mcp]" neuron-doctor mcp` |
| With pip | `pip install "neuron-doctor[mcp] @ git+https://github.com/kemevo/Neuron-Doctor"` | `pip install "neuron-doctor[mcp]"` |

`ask` takes `--netuid` to pick one subnet and `--json` for scripts. Both take
`--api https://your-host` to use another Neuron Doctor instance. The site only
knows the subnets it records (`neuron-doctor ask` lists them when a hotkey is
not found).

## 2. Docker

```bash
docker build -t neuron-doctor https://github.com/kemevo/Neuron-Doctor.git
docker run --rm neuron-doctor ask <hotkey>
```

After an image release: `docker run --rm ghcr.io/kemevo/neuron-doctor ask <hotkey>`.

## 3. Your own collector, alerts and dashboard

```bash
git clone https://github.com/kemevo/Neuron-Doctor && cd Neuron-Doctor
cp deploy/config.docker.yaml config.yaml   # subnets, hotkeys, Telegram
docker compose up -d collector             # snapshots every 100 blocks
docker compose --profile web up -d web     # the web app on 127.0.0.1:8081
docker compose --profile dashboard up -d   # Prometheus and Grafana
```

With your own database, `neuron-doctor mcp --db data/neuron-doctor.sqlite` and
`neuron-doctor check <netuid> <hotkey>` answer from it instead of the site.

## Releases

`.github/workflows/release.yml` publishes the package to PyPI and the image to
`ghcr.io/kemevo/neuron-doctor` when a GitHub release is published. It uses PyPI
trusted publishing, so no token is stored; the project owner sets that up once
on PyPI before the first release.
