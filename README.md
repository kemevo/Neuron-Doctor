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
| On-demand diagnosis of subnets the collector does not record: one live snapshot, the eviction line and a hotkey's place in it, no history (`/#/ondemand`, `/api/ondemand/{netuid}`, `neuron-doctor ondemand`, MCP `diagnose_any_subnet`) | ✅ since 31 Dec 2026 |

## Measured on real chain data

Replay runs the alert engine over recorded snapshots and checks every
deregistration that happened: was a warning sent before it, how early, and how
many warnings fired for hotkeys that were not evicted within 48 hours. Every
count is per registration, so a warning about an earlier registration of the
same hotkey never counts. Fifteen days of mainnet data (blocks
9,679,916-9,788,391, December 2026), 2-hour warning rule:

| Subnet | Scored | Warned before (recall) | Median lead | Precision per alert / per incident | Unneeded per hotkey-week |
| --- | ---: | ---: | ---: | ---: | ---: |
| 13 | 879 | 86.0% | 1.3-1.7 h | 76% / 75% | 0.75 |
| 32 | 897 | 97.2% | 1.3-1.7 h | 85% / 83% | 0.50 |
| 61 | 900 | 98.6% | 1.7-2.0 h | 97% / 97% | 0.10 |
| 101 | 903 | 89.8% | 1.7-2.0 h | 86% / 84% | 0.52 |
| 102 | 895 | 89.4% | 1.0-1.3 h | 100% / 100% | 0.00 |
| **All** | **4,474** | **92.2%** (4,126) | | **88% / 86%** | |

**Scored** leaves out 11 of 4,485 deregistrations: neurons immune beyond the
next snapshot, or seen in only one snapshot. **Lead** is a range because
snapshots are 20 minutes apart. **Precision per incident** counts a warning and
its escalation to critical once. Subnet 13 is the weakest: many miners there
earn exactly the same emission, so a small drop can move one from place 15 to
place 4 in a single snapshot. The live numbers are on the
[accuracy page](https://neurondoctor.mmcpro22.xyz/#/accuracy).

**Prospective test.** The replay's rules were tuned on that same data, so a
frozen copy of the engine (commit b4389eb) has been logging every warning the
moment it is made since 23 December 2026, 23:06 UTC, into a hash-chained log,
with no notifications. In its first 12 hours it warned 145 of 161 evictions
(90.1%) a median 1.3 hours ahead, counting a warning only if it was written
before the eviction happened; its precision is judged only once each warning's
48 hours have passed. It covers subnets 13, 32, 61, 101 and 102 only. Audit of
its restart on 24 December: [docs/prospective-audit-2026-12-24.md](docs/prospective-audit-2026-12-24.md).

**Early and confirmed warnings.** The live rule waits for two readings before
a warning goes to Telegram. Since 24 December the web also shows the first
reading as an early warning. On the same 15 days that would have warned 75.5%
of evictions at least an hour ahead instead of 68.2%, for 18% more unneeded
early warnings, which is why they stay off Telegram by default. Five rules were
compared this way: [docs/shadow-strategies.md](docs/shadow-strategies.md).

**What the audit found.** An earlier version left 528 deregistrations out as
"still immune". `neuron-doctor audit-evictions` showed that 521 of them were
neurons whose immunity ran out between two snapshots and which were evicted
within minutes. Neuron Doctor now warns before immunity ends when a neuron
would then be near the front of the line.

Subnets 114, 44 and 80 are recorded from 24 December 2026 and are not in these
figures yet. How everything is computed: [docs/accuracy.md](docs/accuracy.md). Short project texts: [docs/pitch.md](docs/pitch.md).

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

Ask the live site about any hotkey on a recorded subnet, with nothing to set up
([uv](https://docs.astral.sh/uv/) runs it without installing):

```bash
uvx --from git+https://github.com/kemevo/Neuron-Doctor neuron-doctor ask <hotkey>
```

Give an AI agent the same answers through MCP (Claude Desktop, Cursor and
others), again from the live site:

```json
{"mcpServers": {"neuron-doctor": {"command": "uvx", "args": [
  "--from", "neuron-doctor[mcp] @ git+https://github.com/kemevo/Neuron-Doctor",
  "neuron-doctor", "mcp"]}}}
```

Both only read the site's public API. `--api <url>` points them at your own
instance. Once the package is on PyPI these become `uvx neuron-doctor ask
<hotkey>` and `uvx --from "neuron-doctor[mcp]" neuron-doctor mcp`; see
[docs/install.md](docs/install.md).

### Record your own data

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

## Continuous monitoring and on-demand diagnosis

Every answer says which of the two it is.

- **Continuous monitoring**: the collector records the subnets in its config every
  100 blocks. Alerts, the accuracy figures, the forward test and root cause analysis
  come only from this data.
- **On-demand diagnosis**: any other subnet, read once from the chain when someone
  asks. It shows what one snapshot supports (the eviction line, a hotkey's place in
  it, immunity left, incentive and validator weights now) and says what it cannot
  (time until eviction, changes over time and their causes, alerts, accuracy). On
  the public site each subnet is read at most once every 20 minutes, with at most 20
  new chain reads an hour in all, one read per subnet at a time, and none while the
  collector runs or just after it recorded a failed read. Nothing read on demand
  goes into the recorded history, and the only statistics kept are anonymous counts
  per subnet (`/api/ondemand-stats`).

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

## How it differs from other tools

Read from each project's public page and repository on 27 December 2026; none
of their code was run, and their own claims are marked as such. "Not seen"
means the public page and repository did not show it, not that it cannot exist.

| | Neuron Doctor | Preflight (Prune Radar) | Yuma Replay | Epochdiff | bittensor-exporter | Taostats Pro Mining |
| --- | --- | --- | --- | --- | --- | --- |
| Eviction risk | place in the line and hours left | 1- and 7-day eviction probability per UID | for miners earning nothing | not seen | eviction order | "danger zone" list |
| Warning before deregistration | Telegram and web, hours ahead | alert when the 7-day risk passes 50% | not seen | not seen | generic alert rules | not documented |
| Accuracy measured | 15-day replay and a frozen prospective test that logs each warning before the outcome | held-out AUC 0.939 (1 day), 0.926 (7 days) (its own claim) | its own test of causes on 49 drops | matches the chain on 142 subnets (its own claim) | not seen | not documented |
| Why earnings dropped | ranked causes with on-chain evidence | names the validators whose support moved it (`preflight why`) | re-runs the chain's consensus code | splits a drop by named validators | not its aim | not documented |
| Coverage | 14 subnets recorded, 5 measured | all subnets | 136 subnets in its drop list | any subnet, command line | any subnet, self-hosted | all subnets |
| Install | live site, Docker, pip from source | hosted site, Telegram | one command | command line | ready image, Kubernetes | hosted, account |
| For AI agents | read-only MCP server | MCP server | not seen | not seen | not seen | not documented |

KappaTrace (splits a change into weight, stake and clipping, 8 ready examples)
and UID Survival Radar (same question as ours: place in line, immunity, earnings
needed; no alerts or accuracy measure) are close too.

Where others are ahead: Preflight covers every subnet and gives a probability;
Yuma Replay and Epochdiff prove a cause by recomputing the chain's numbers;
bittensor-exporter ships far more metrics and alert rules and installs in one
command. Neuron Doctor's part is the warning hours before the eviction, logged
before the outcome and scored afterwards.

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
