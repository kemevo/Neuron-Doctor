# Site speed, measured by layer (24 Dec 2026)

## How it was measured

- 60 requests per endpoint for six endpoints, before and after the changes
  below (720 requests in all), paced under the API's rate limit. Each request
  opened a new connection, as a first visitor does.
- "Public" goes through Cloudflare: DNS, TCP, TLS, time to first byte (TTFB)
  and total, timed separately. "Local" goes straight to the app on the server.
- "App" is the server's own time from the `Server-Timing` header (added for
  this), so TTFB minus app is the time spent on the network and in the tunnel.
- In-process: the same answers timed inside the app, with the share spent in
  SQLite calls (cProfile; a lower bound, as row iteration is not counted).
- At the same time: host CPU (user, system, iowait, steal), CPU and IO
  pressure (PSI), disk traffic, the web container's CPU throttling, ping.
- Limitation: the public requests start on the same server, so DNS, TCP and
  TLS are the server's path to Cloudflare (Frankfurt), not a visitor's. A
  visitor elsewhere adds their own distance to Cloudflare; the tunnel leg is
  the same.

## Results (milliseconds)

Before (13:33-13:40 UTC, web container at 0.5 CPU):

| Endpoint | Public total p50 / p95 / p99 | App p50 / p95 / p99 | Network (TTFB minus app) p50 / p95 / p99 |
|---|---|---|---|
| health | 188 / 598 / 971 | 43 / 128 / 232 | 87 / 175 / 335 |
| subnets | 175 / 653 / 1092 | 45 / 152 / 506 | 87 / 236 / 541 |
| diagnosis | 208 / 402 / 626 | 79 / 161 / 211 | 89 / 167 / 243 |
| explore | 130 / 535 / 968 | 3 / 13 / 24 | 88 / 196 / 447 |
| accuracy | 127 / 286 / 338 | 3 / 9 / 18 | 85 / 137 / 144 |
| static CSS | 128 / 369 / 460 | 4 / 5 / 5 | 82 / 212 / 260 |

After (13:58-14:05 UTC, 1 CPU and the subnet list kept for 30 s):

| Endpoint | Public total p50 / p95 / p99 | App p50 / p95 / p99 | Network p50 / p95 / p99 |
|---|---|---|---|
| health | 121 / 293 / 408 | 2 / 5 / 5 | 84 / 127 / 140 |
| subnets | 114 / 250 / 927 | 3 / 21 / 48 | 79 / 106 / 214 |
| diagnosis | 172 / 416 / 485 | 58 / 149 / 267 | 85 / 156 / 169 |
| explore | 120 / 239 / 266 | 2 / 6 / 15 | 84 / 123 / 179 |
| accuracy | 125 / 298 / 382 | 3 / 16 / 51 | 86 / 156 / 227 |
| static CSS | 114 / 254 / 679 | 3 / 3 / 3 | 78 / 217 / 323 |

DNS p50 about 2 ms, TCP p50 about 4 ms, TLS p50 about 26 ms in both runs. The
largest single requests (1.6 to 2.6 s) were each one slow TLS handshake or
first byte on the network side, not app time.

In-process, before → after: subnet list 178 → 54 ms, diagnosis 136 → 55 ms
(about 60% in SQLite), X-Ray 94 → 31 ms, picking the Explore examples 613 →
254 ms (now done in the background).

## What the server was doing

- Host CPU about 92% idle, steal 0%, iowait 0.1% (p95 2%), IO pressure under
  1.3%, disk writes under 5 MB per 4 s, no reads. Ping to 1.1.1.1 averaged
  4.6 ms (max 25 ms) in this run; an earlier ping that day reached 157 ms.
- The other services on the server (the validator nodes, the job agent, the
  collector, the experiment) did not show up as load during the test.
- The web container's own CPU quota did: at 0.5 CPU it was throttled in 538
  of 5,435 scheduler periods (10%, 26 s in total). That is why app time had
  long tails while the server itself was idle. Event-loop delay was not
  measured inside the process; the local health answer (p95 178 ms before,
  5 ms after) shows the same tail.

## Conclusions

1. The app is not the main cost now: for most answers it takes 2-60 ms; the
   network and tunnel take about 85 ms at the median and 110-320 ms at p95.
2. The earlier 2-4 s requests were tail cases from two sources: the web
   container's CPU quota (fixed) and occasional slow handshakes on the
   network side (not fixable in the app).
3. The diagnosis is the slowest answer (58 ms median in the app, mostly
   SQLite). Not worth changing before the deadline.
4. A Cloudflare cache rule would remove the tunnel leg only for the few
   cacheable answers (docs/cache-policy.md). It is optional now.

Changes made: web container 0.5 → 1 CPU (1c7cbf4), subnet list kept for 30 s
(4dfff8d), Server-Timing and per-answer Cache-Control (49d4fae), Explore draws
at once and refreshes its examples in the background (ee64626, d324bde), tunnel
over http2 (7dcea48; it did not change the latency).


## Real page flows (24 Dec 2026, 14:37-14:48 UTC)

What a visitor waits for on each view: the API calls the page makes, in the same
order, timed from the server through Cloudflare to the public address. Sixteen SN13
miners from the eviction line, one round every ~45 s to stay under the 60/min limit.
"First" opens a new connection and asks for that miner for the first time; "repeat"
asks for the same view again on a warm connection. Browser rendering and the static
files are not included. No request failed or was rate-limited.

| View | Calls | First P50 | First P95 | Repeat P50 | Repeat P95 |
|---|---|---|---|---|---|
| Diagnosis | find, subnets, diagnosis | 277 ms | 464 ms | 182 ms | 350 ms |
| Timeline | find, subnets, timeline | 681 ms | 1,760 ms | 149 ms | 210 ms |
| X-Ray | find, subnets, xray | 250 ms | 413 ms | 185 ms | 245 ms |
| Explore | explore, subnets, accuracy (in parallel) | 106 ms | 694 ms | 105 ms | 187 ms |
| Replay | replay | 62 ms | 158 ms | 46 ms | 242 ms |

The first Timeline view of a miner is the slowest (it reads a week of snapshots);
asking again is fast because the result is cached. Explore's first-round P95 includes
the request right after the web container restarted.

### Guided tour, in a browser (remote Chromium, same day)

- Auto play, desktop: 76 s from step 1 to the end screen, of which 1 s waiting for data.
- Time to step 1 ready: 1.76 s on the first visit after a deploy (new script and
  stylesheet; page HTML 482 ms), 0.94 s on a repeat visit (data 403 ms).

## Timeline after the eviction-line cache (24 Dec 2026, 18:02-18:12 UTC)

Same method and the same 16 SN13 miners as above, after commit fe26d71.

| Timeline | Before | After | Target |
|---|---|---|---|
| First view P50 | 681 ms | 205 ms | < 400 ms |
| First view P95 | 1,760 ms | 444 ms | < 800 ms |
| Repeat P95 | 210 ms | 174 ms | < 250 ms |

Inside the app (no network), a first timeline took a median 405 ms before and
52 ms after, over 234 miners on SN13, SN32 and SN102 (current miners, miners that
left, and hotkeys that registered more than once). Of the 234 answers, 232 were
byte-for-byte the same on the first pass; the other two were the same when run
again, most likely because a new snapshot arrived between the two calls.

Where the time went before: reading about 133,000 neuron rows for a week of
snapshots (~0.39 s) and working out the eviction line again for each one
(~0.1 s); building the events took 2 ms. Now the web app keeps each snapshot's
eviction line in memory (16 bits per UID) and reads only the miner's own ~500
rows. The cache is filled for every subnet in the background after start
(~0.45 s per subnet) and grows by one snapshot at a time.

Cost: no new service, file or index. The web container used 85 MiB right after
start and 131 MiB after the measurement run (limit 256 MiB; it used 110 MiB
earlier in the day with an older uptime), so the cache and the answers kept in
memory add tens of megabytes at most. The collector, forward test and frequent
measurement experiment are untouched.

### What the equality check covered

The cached Timeline was compared with the old computation on real data twice.

1. **First run** (24 Dec, ~17:50 UTC): 234 hotkeys on SN13, SN32 and SN102; 232
   identical, one different on SN13 and one on SN32. Both were identical when
   re-run alone, twice.
2. **Fixed read** (24 Dec, 18:59-19:01 UTC): both computations inside one SQLite
   read transaction, so no new snapshot could appear between them. 235
   (subnet, hotkey) pairs, all identical:

| Subnet | Pairs | Taken from |
|---|---:|---|
| SN13 | 81 | every 6th current neuron, 25 that left in the window, 15 registered more than once, 15 whose UID changed, the 1 that differed in run 1 |
| SN32 | 75 | the same groups, and its 1 that differed in run 1 |
| SN102 | 79 | the same groups |

The groups overlap (a hotkey that registered again usually also changed UID), so
they add up to more than the pair counts; each pair was compared once. A hotkey
on two subnets counts once per subnet. The first run's two differences are most
likely a snapshot written between the two computations; no snapshot was written
during the fixed-read run, which rules that out there but does not prove it for
run 1.
