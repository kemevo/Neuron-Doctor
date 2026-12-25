---
name: neuron-doctor
description: Diagnose a Bittensor miner or validator from recorded public chain data with Neuron Doctor - why it is not earning, how close it is to deregistration, which validators stopped weighting it, and what would change its outlook. Use when someone asks about a hotkey's health, eviction risk, lost emissions or validator weights on a subnet.
---

# Neuron Doctor

Neuron Doctor answers from data its collector recorded from the public chain.
It is read-only: never ask for a wallet, a seed phrase or a private key, and
never suggest signing anything.

## Tools

With the MCP server (`neuron-doctor mcp --db <path>`, or `neuron-doctor mcp` alone to answer
from the public site, https://neurondoctor.mmcpro22.xyz):

| Tool | Use it for |
| --- | --- |
| `find_hotkey(hotkey)` | which recorded subnets a hotkey is on, first when the subnet is unknown |
| `check_neuron(netuid, hotkey)` | health score, findings with evidence, likely causes |
| `get_eviction_line(netuid)` | who is next to be evicted, whose immunity ends soon |
| `simulate_survival(netuid, hotkey, emission_change_pct)` | place in line and time left under other emissions or registration rates |
| `validator_xray(netuid, hotkey)` | which validators stopped or reduced weight on a miner, and how much support it lost (what changed, not why) |
| `get_incident_timeline(netuid, hotkey)` | what changed, in order |
| `list_subnets()` | what is recorded and how fresh it is |

Without MCP, the CLI gives the same answers: `neuron-doctor check`, `xray`,
`survival`, `timeline`, each with `--json`.

## How to answer

1. Lead with what the person should do, then the evidence: place in line,
   time left, the cause and its evidence.
2. Every answer carries the block and the data's age. Say so when the data is
   more than an hour old.
3. Causes are likely causes with a confidence, not certainties. Quote their
   evidence; do not add causes the tool did not give.
4. Time left is an estimate from the last three days' registration rate.
   Say "about".
5. Simulations hold everything else as it is now; say that when you quote one.
6. On commit-reveal subnets, on-chain weights lag the validators' real scores.
7. `check_neuron` gives `actions` in priority order: follow that order rather
   than quoting each cause's fix on its own.
8. Keep `eviction_risk` apart from `operational_score`: a miner can run fine
   and still be next in line, because the line is ordered by emission.
9. An evidence `reference` is labelled by `reference_kind` ("before",
   "warning threshold", "validator median"...). Say which it is; a threshold is
   not an earlier value.
