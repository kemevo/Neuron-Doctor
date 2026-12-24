# Cache policy (prepared 24 Dec 2026; Cloudflare settings not changed)

The site sends a `Cache-Control` header with every answer (since commit
49d4fae). Browsers follow it today. Cloudflare follows it for static files
today; for JSON it would follow it only once a Cache Rule allows it, and none
has been added. The zone is on the Free plan.

## What each answer says

| Content | Header | Browser | Cloudflare (only with a rule) |
|---|---|---|---|
| Versioned JS and CSS (`/static/...?v=<hash>`) | `public, max-age=31536000, immutable` | 1 year | 1 year |
| Logo and images (`.svg`, `.png`, `.ico`) | `public, max-age=604800` | 7 days | 7 days |
| Unversioned static file | `no-cache` | revalidate | revalidate |
| The page (`/`) | `no-cache` | revalidate | not cached |
| Explore and example picks (`/api/explore`, `/api/examples`) | `public, max-age=60, s-maxage=180, stale-while-revalidate=300` | 1 min | 3 min |
| Fixed replay data (`/api/replay`) | `public, max-age=3600, s-maxage=86400` | 1 h | 24 h |
| Accuracy reports (`/api/accuracy`, `/api/rca-accuracy`) | `public, max-age=60, s-maxage=300` | 1 min | 5 min |
| Everything else under `/api/`: diagnosis, X-Ray, simulator, timeline, coldkey portfolio, find, health, data freshness, forward test, subnet pages | `no-store` | never | never |

`no-store` on live answers also protects them if a broad rule such as Cache
Everything were ever added by mistake.

## The rule to add later, if wanted (not done)

One Cache Rule, limited to this host and these paths:

- When: hostname equals `neurondoctor.mmcpro22.xyz` AND URI path is one of
  `/api/explore`, `/api/examples`, `/api/replay`, `/api/accuracy`,
  `/api/rca-accuracy` (and the same under `/api/v1/`).
- Then: eligible for cache; edge TTL "use cache-control header if present,
  bypass cache if not"; browser TTL "respect origin".
- Not Cache Everything; not on the root domain or `pft`.
- Check after adding: `cf-cache-status: HIT` and a growing `age` header on the
  second request; `cf-cache-status` absent or `BYPASS`/`DYNAMIC` on
  `/api/diagnosis/...`.

Free plans include Cache Rules. Whether a 3-minute edge TTL from the origin
header is honoured on Free should be confirmed on the zone when the rule is
added. The zone's Browser Cache TTL setting (currently it sends `max-age=14400`
on static files) can override `no-cache`; with versioned file names this does no
harm.
