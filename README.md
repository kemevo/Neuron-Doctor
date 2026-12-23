# Neuron Doctor

**[Live demo: neurondoctor.mmcpro22.xyz](https://neurondoctor.mmcpro22.xyz/)** ·
[Watch a real eviction](https://neurondoctor.mmcpro22.xyz/#/replay) ·
[Accuracy](https://neurondoctor.mmcpro22.xyz/#/accuracy) ·
[API](https://neurondoctor.mmcpro22.xyz/#/api) · MIT licence

**Why is my Bittensor miner not earning, and am I about to be deregistered?**

Neuron Doctor reads public chain state for any subnet and answers that question
for a hotkey: where it stands in the eviction order, how long its immunity
lasts, how it compares with the rest of the subnet, and *why* its earnings
dropped, with the on-chain evidence behind every cause it names. It records
history so every diagnosis can be replayed and checked, and it warns on
Telegram before a deregistration, not after.

> Built for the 2026 Bittensor Global Hackathon (Developer Tools &
> Infrastructure track). A collector has been running on mainnet since
> 22 December 2026.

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
| Validator X-Ray: which validators stopped weighting a miner | ✅ |
| Survival simulator: place in line under other emissions | ✅ |
| Validator concentration (HHI, effective validators) and a what-if of validators stopping, beside the subnet's usual level | ✅ |
| Registration heatmap by weekday and hour, unobserved hours marked | ✅ |
| Compare two neurons, or one with same-role groups, from one snapshot | ✅ |
| Diagnosis pinned to a block, with copyable link, Markdown and JSON | ✅ |
| Prospective test: frozen rules log warnings as they happen ([docs/accuracy.md](docs/accuracy.md)) | ✅ running since 23 Dec 2026 |
| Read-only MCP server and agent skill | ✅ ([docs/mcp.md](docs/mcp.md)) |

## Measured on real chain data

Replay runs the alert engine over recorded snapshots and checks every
deregistration that happened: was a warning sent before it, how early, and how
many warnings fired for hotkeys that were not evicted within 48 hours.
Fourteen days of mainnet data (December 2026), 2-hour warning rule:

| Subnet | Observed | Scored | Warned before (recall) | Median lead | Unneeded warnings per hotkey-week |
| --- | ---: | ---: | ---: | ---: | ---: |
| 13 | 863 | 861 | 87% | 1.3–1.7 h | 0.75 |
| 32 | 880 | 879 | 98% | 2.0–2.3 h | 0.50 |
| 61 | 863 | 856 | 99% | 1.7–2.0 h | 0.20 |
| 101 | 887 | 886 | 90% | 2.0–2.3 h | 0.50 |
| 102 | 877 | 877 | 90% | 1.0–1.3 h | 0.00 |
| **All** | **4,370** | **4,359** | **92%** | | |

**Scored** leaves out 11 deregistrations: 7 of neurons immune beyond the next
snapshot and 4 seen in only one snapshot. Recall is measured on the scored
ones. **Lead** is a range because snapshots are 20 minutes apart: from the
first warning to the last snapshot that still had the hotkey, and to the first
one without it.

**What the audit found.** An earlier version left 528 deregistrations out as
"still immune". `neuron-doctor audit-evictions` showed that 521 of them were
neurons whose immunity ran out between two snapshots and which were evicted
within minutes, at the front of the line. Neuron Doctor now warns before
immunity ends when a neuron would then be near the front, and it caught 99.6%
of those 521 in replay. Only 7 evictions of still-immune neurons remain, all on
subnet 61.

Targets were at least 80% warned and under one unneeded warning per hotkey per
week. How the numbers are computed, and how other thresholds compare, is in
[docs/accuracy.md](docs/accuracy.md).

## Demo

```bash
pip install -e .
curl -LO https://github.com/kemevo/Neuron-Doctor/releases/download/demo-data/sn102-eviction.sqlite.gz
neuron-doctor demo --dataset sn102-eviction.sqlite.gz
```

The dataset (from the `demo-data` release) holds two days of subnet 102,
150 snapshots about 20 minutes apart, until one real miner was deregistered.
The replay on the website is built from this same file. The demo replays it:
the alerts the engine sends, the incident timeline, the diagnosis at the first
warning, and how long before the deregistration each warning came. The
`demo-dataset` workflow rebuilds the file from public chain data, so anyone can
check it was not made by hand. Times in a rebuilt dataset are estimated from
block numbers (12 s per block), so they can differ from the live alerts by a
few minutes.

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
neuron-doctor suggest-watch 13       # pick example hotkeys to watch on a subnet
neuron-doctor xray 13 <hotkey>       # which validators weight it, which stopped
neuron-doctor survival 13 <hotkey>   # place in line if its emission changed
neuron-doctor audit-evictions        # check recorded evictions against the model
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
the subnet's registration rate over the last three days to estimate how long
that place lasts. The estimate is only as good as that rate: when registrations
slow down, a neuron lasts longer than estimated.

A warning opens when the hotkey is third in line or nearer, or expected to be
evicted within 2 hours, on two readings in a row. It is critical within 1 hour
or first in line, and a critical eviction warning goes out on the first reading.

## Root cause analysis

When a hotkey's emission drops, Neuron Doctor compares it with its own last 24
hours and with the subnet median, and names the causes the chain data supports,
each with its evidence and a confidence:

| Cause | Evidence |
| --- | --- |
| The whole subnet dropped | subnet median fell by a similar share |
| Validators stopped scoring the miner | fewer validators set weight on it than before, or none |
| No axon on chain | the miner publishes no IP and port |
| Other miners scored higher | the same validators still weight it, but give it a smaller share |
| Validator not setting weights | blocks since the last weights exceed the activity cutoff |
| Weights off consensus | VTrust well below the validator median |
| No validator permit | stake below the lowest permitted validator |
| Re-registered | its registration block changed |
| Lowest emission while not immune | the next registrations evict it |

## Compared with Taostats

[Taostats Pro Mining](https://taostats.io/docs/understanding-taostats/taostats-pro/taostats-pro-mining)
already tracks a coldkey's miners across subnets, shows a "danger zone" of
miners close to deregistration, immune counts, deregistered hotkeys and
earnings. Its documentation (read 23 December 2026) does not describe alerts,
a time estimate, or why a miner is at risk. Neuron Doctor's part:

| | Taostats Pro Mining | Neuron Doctor |
| --- | --- | --- |
| Miners near deregistration | yes (danger zone) | yes, with place in line |
| Immunity | yes | yes, blocks left |
| Time left before eviction | not documented | estimate from the registration rate |
| Why earnings dropped, with evidence | not documented | root-cause analysis |
| Alert before deregistration | not documented | Telegram |
| Accuracy measured on past evictions | not documented | replay, published above |
| Open source, self-hosted, no account | no | yes |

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
