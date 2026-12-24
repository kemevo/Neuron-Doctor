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
