# Case: SN102 UID 68 lost all of its validators (kept for the final demo)

Recorded on mainnet, checked against the chain on 24 Dec 2026.

- Miner: SN102, UID 68, hotkey `5FHbcakGVio9X65xgWUYz5rt1q1g6nkniJK56NusaPECXRA3`.
- Earlier window: blocks 9786067 to 9788118 (23 Dec 2026, 14:47 to 21:38 UTC).
- Pinned block: 9792372 (24 Dec 2026, 11:48 UTC).
- What changed: validators UID 0, 85, 91, 171 and 200 each gave the miner a
  quarter of their weight in the earlier window (each weighted 4 miners). At the
  pinned block each still weights 4 miners, but none of them is UID 68. Together
  they had given 100% of its weight; the largest gave 47% of its stake-weighted
  support, and the support was concentrated (effective validators 2.55).

Pinned view, which keeps showing this case:
https://neurondoctor.mmcpro22.xyz/#/check/5FHbcakGVio9X65xgWUYz5rt1q1g6nkniJK56NusaPECXRA3/102/xray/9792372

## How it can be checked by anyone

The file `sn102-uid68-validator-loss.json` lists, for each of the three blocks,
the block hash, the hotkey at UID 68 and each validator's share of weight to
UID 68, as recorded by the collector and as read back from the public archive
node. To repeat the check, query an archive node at each block hash:
`SubtensorModule.Keys(102, 68)` and `SubtensorModule.Weights(102, v)` for
v in 0, 85, 91, 171, 200. All values matched on 24 Dec 2026 at 13:55 UTC.

The collector keeps every snapshot (nothing is pruned), so the pinned view
keeps working; the JSON file is the copy that does not depend on the server.

What this case does not show: why the validators moved their weight. On-chain
data shows that they did and when, not their reason.
