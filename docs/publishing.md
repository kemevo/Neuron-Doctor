# Publishing the web app

The web app is read-only and needs no account or wallet, so it can be public.
The recommended way keeps every port on the server closed: a Cloudflare
Tunnel makes an outbound connection to Cloudflare, which serves the site over
HTTPS and absorbs abusive traffic.

1. In the Cloudflare dashboard: Zero Trust, Networks, Tunnels, Create a
   tunnel, Cloudflared. Name it `neuron-doctor`.
2. On the install step, copy only the token (the long string after
   `--token`). Do not run the commands shown there.
3. Add a public hostname: your subdomain and domain, service type HTTP,
   URL `web:8080`. Cloudflare creates the DNS record.
4. On the server, add the token to `.env` next to `docker-compose.yml`
   (`chmod 600 .env`):

   ```
   CLOUDFLARE_TUNNEL_TOKEN=<token>
   ```

5. Write the accuracy and replay files the pages show, then start the web app
   and the tunnel:

   ```bash
   docker compose run --rm collector replay --db /data/neuron-doctor.sqlite --out /data/accuracy.json
   docker compose run --rm collector export-replay --out /data/replay.json --dataset /data/sn102-eviction.sqlite.gz
   docker compose --profile web up -d
   ```

The web container runs with a read-only file system, no capabilities and a
256 MB memory limit; it opens the database read-only and answers each visitor
from recorded data, never from the chain. To take the site down:
`docker compose --profile web stop web tunnel`, and delete the tunnel in the
dashboard.
