# Explore Neuron Doctor: design

A page at `#/explore` where a visitor can try every feature in one click each,
on live mainnet data, without knowing a hotkey.

## Can it be built from what exists?

Yes. Every feature already has its own route and view; what is missing is a
place that lists them with a ready example. The page only composes links into
the existing views, with example parameters filled in. No view needs to be
rebuilt and no engine code changes.

| Feature | Existing route | Example it needs |
| --- | --- | --- |
| Diagnosis, root causes, actions | `#/check/<hotkey>/<netuid>` | live healthy, at-risk and critical miners (`/api/examples` gives these today) |
| Early and confirmed warnings | subnet page, "Early warning" filter | a subnet with a warning open now |
| Validator X-Ray | `#/check/<hk>/<n>/xray` | a miner that a validator stopped weighting in the last day |
| Survival simulator | `#/check/<hk>/<n>/simulator` | the at-risk example |
| Compare two neurons | `#/check/<hk>/<n>/compare` | the at-risk example against the subnet median |
| Incident timeline | `#/check/<hk>/<n>/timeline` | a miner evicted in the last week |
| Diagnosis as of a past block | `#/check/<hk>/<n>/diagnosis/<block>` | the same evicted miner, at its last block |
| Subnet: eviction line, heatmap | `#/subnet/<n>` | any recorded subnet; the judges' 114, 44, 80 marked "not yet measured" |
| Coldkey portfolio | `#/portfolio/<coldkey>` | a coldkey with several hotkeys |
| Real incident replay | `#/replay` | already published |
| Accuracy: replay, prospective test, root cause | `#/accuracy` | none |
| Data freshness | `#/status` | none |
| API, CLI, MCP | `#/api`, `#/integrations` | copy-ready `neuron-doctor ask` and MCP lines |

Missing today: four example picks (a miner a validator stopped weighting, a
recently evicted miner with its last block, a coldkey with several hotkeys, a
subnet with an open early warning). They come from data already recorded, so
`/api/examples` grows by four fields, picked once per new snapshot and cached
like the current ones.

## Layout

1. One line on what the page is: "Every feature on live mainnet data. Each
   card opens the real view with a real example."
2. Cards in four groups, each with the question it answers, the example used
   (subnet, uid, why it was picked) and one button:
   - **Is my miner in trouble?** Diagnosis, early warning, survival simulator.
   - **Why did it change?** Root causes, Validator X-Ray, compare, timeline.
   - **What happened before?** Past-block diagnosis, incident replay.
   - **Whole subnet and portfolio.** Subnet page, coldkey portfolio.
3. A strip "How far to trust it": the accuracy figures, and which subnets are
   measured and which are recorded but not yet measured.
4. "Use it elsewhere": the `neuron-doctor ask` line, the MCP config and the
   API base address, each with a copy button.
5. Examples change as the chain moves; each card says when its example was
   picked, and falls back to the recorded incident when no live miner is in
   that state.

Linked from the top bar ("Explore") and from the home page under the search
box ("No hotkey? Explore every feature").

## Size

About half a day: one route and view in `app.js`, four example picks in
`service.examples`, tests for the picks. After 31 December the on-demand
subnet check gets a card here too, labelled as a one-off reading.
