# Neuron Doctor

**Why is my Bittensor miner not earning, and am I about to be deregistered?**

Neuron Doctor reads public chain state for any subnet and answers that question
for a hotkey: where it stands in the eviction order, how long its immunity
lasts, how it compares with the rest of the subnet, and *why* its earnings
dropped, with the on-chain evidence behind every cause it names. It records
history so every diagnosis can be replayed and checked, and it warns on
Telegram before a deregistration, not after.

> Status: under active development for the 2026 Bittensor Global Hackathon
> (Developer Tools & Infrastructure track). See the roadmap below.

## What it does

| Feature | State |
| --- | --- |
| Collector: periodic snapshots of whole subnets into SQLite | ✅ |
| Chain reader on the official `bittensor` SDK (read-only, no keys) | ✅ |
| Health checks: registration, immunity, eviction rank, incentive vs median | ✅ |
| Validator checks: weight freshness, VTrust, permit | ✅ |
| Evidence-based root cause analysis with suggested fixes | ✅ (first version) |
| Incident timeline per hotkey | ✅ |
| Replay mode over recorded data, with false-alarm measurement | ✅ |
| Telegram alerts (state changes, daily report) | ✅ |
| Prometheus `/metrics` and a Grafana dashboard | ✅ |

## Principles

- **Evidence or silence.** Every cause in a report cites the block, the value and
  the threshold it rests on. A cause without evidence is not reported.
- **Low false alarms.** No alert from a single reading, separate open/close
  thresholds, subnet-wide drops suppress personal alerts, one alert per incident.
- **Read-only.** Neuron Doctor never asks for a wallet, a key or a seed phrase.
  It reads public state, the same data any block explorer shows.
- **Reproducible.** The same recorded data always gives the same report, which
  is how the tests and the demo work.

## Quick start

```bash
pip install -e ".[all]"
cp config.example.yaml config.yaml   # pick subnets and hotkeys
neuron-doctor collect --once         # one snapshot per subnet
neuron-doctor db-stats               # what has been recorded
neuron-doctor check 13 <hotkey>      # diagnose a hotkey from recorded data
neuron-doctor timeline 13 <hotkey>   # what happened to it, in order
neuron-doctor replay                 # re-run the engine and score its warnings
neuron-doctor rank-subnets           # subnets with the most registrations (evictions)
```

No network? `neuron-doctor simulate` writes a reproducible synthetic database.

### Docker

```bash
cp deploy/config.docker.yaml config.yaml
docker compose up -d collector
```

Add Prometheus and Grafana (dashboard on `127.0.0.1:3000`):

```bash
docker compose --profile dashboard up -d
```

The collector reads each subnet every `interval_blocks` (default 100 blocks,
about 20 minutes), pacing its requests to stay light on public RPC nodes.

## How eviction risk is computed

On a full subnet, a new registration evicts the **non-immune neuron with the
lowest emission** (ties: older registration block, then lower UID). A neuron is
immune for `immunity_period` blocks after it registers. Neuron Doctor ranks
every non-immune neuron by that rule to find a hotkey's place in line, and uses
the subnet's recent registration rate to estimate how long that place lasts.

## Development

```bash
pip install -e ".[dev]"
ruff check src tests
pytest
```

Tests run offline against `neuron_doctor.fake.SimulatedSubnet`, a deterministic
subnet model that uses the chain's eviction rule and scripted incidents.

## Disclosure

This project was started during the 2026 Bittensor Global Hackathon. It is
written with AI assistance (Claude); all code is reviewed and tested in this
repository.

## License

MIT
