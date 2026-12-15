# BolKhata AI - backend behind HTTPS (plan and files)

Status: **prepared, not bought, not run.** No server, domain or tunnel is live.
This folder holds the files for Route B. Route A needs no files.

## What the app needs from the host

- One public HTTPS address, for example `https://khata.example.com`.
- `TRUSTED_PROXY_HOSTS` set to the proxy address. The login rate limit
  (5 bad logins per 15 minutes per IP) must see the real client IP.
  Without it, every client looks like the proxy and 5 bad logins block everybody.
- The SQLite file `bolkhata.db` on a disk that survives a restart.
- The daily backup (see `backend/app/auto_backup.py`), best on a second disk.

The Android app points to the server through **Server address** on the login
screen. It accepts a full `https://` URL. No APK rebuild is needed to change host.

## Route A - free today: PC + Cloudflare quick tunnel

Good for a test. Not good for a shop, because the PC must stay on.

1. Install `cloudflared` on this PC.
2. Start the API on the PC: `bash tools/run-backend-lan.sh` (port 8000).
3. In `backend/.env` set `TRUSTED_PROXY_HOSTS=127.0.0.1`, then restart the API.
   `cloudflared` runs on the same PC, so the API sees the tunnel as `127.0.0.1`.
4. Start the tunnel: `cloudflared tunnel --url http://127.0.0.1:8000`.
   Copy the printed `https://....trycloudflare.com` URL.
5. Put that URL in **Server address** in the app.

Notes:
- The quick tunnel URL changes on every start. A named tunnel with a Cloudflare
  account gives a stable URL, still free.
- Traffic is HTTPS from the phone to Cloudflare, and plain HTTP from Cloudflare
  to the PC. Fine for a test only.
- Check: 5 bad logins from the phone give `429`. A bad login from the PC then
  still gives `401`.

## Route B - paid later: small VPS + Docker Compose + Caddy

Files: `Dockerfile` and `.dockerignore` in `backend/`, and in this folder:
`docker-compose.yml`, `Caddyfile`, `.env.example`.

Setup on the VPS:

1. Buy a small VPS (1 vCPU, 1 GB RAM is enough) and a domain.
2. Point the domain's DNS `A` record at the VPS IP.
3. Install Docker with the Compose plugin.
4. Copy the repo to the VPS.
5. `cp deploy/.env.example deploy/.env`, then fill in the domain, e-mail,
   `AUTH_SECRET`, login and API keys.
6. Start:
   `docker compose --env-file deploy/.env -f deploy/docker-compose.yml up -d --build`
7. Create the login: `docker compose --env-file deploy/.env -f deploy/docker-compose.yml run --rm api python -m app.seed`
8. Open `https://<your-domain>/api/health` -> `{"status":"ok"}`.

What the compose file does:
- `api` is built from `backend/`, runs as a non-root user, one uvicorn worker.
  Its port 8000 is **not** published to the host; only Caddy can reach it.
- `caddy` listens on 80 and 443, gets a free certificate from Let's Encrypt,
  and forwards to `api:8000`. Caddy sets `X-Forwarded-For` to the real client IP.
- Fixed IPs on the private network `edge` (172.28.0.0/24):
  Caddy `172.28.0.2`, API `172.28.0.3`.
  The API gets `TRUSTED_PROXY_HOSTS=172.28.0.2`, the only peer that can reach it.
- Data lives on named volumes: `khata-data` for `bolkhata.db` and `backups/`,
  `caddy-data` for certificates.

Check the proxy setting after start:
- 5 bad logins from the phone -> `429`.
- A bad login from a PC right after -> `401` (different client IP, not blocked).
  If the PC also gets `429`, `TRUSTED_PROXY_HOSTS` is wrong.

### Operations on the VPS

- Seed login: `... run --rm api python -m app.seed`
- List backups: `... exec api python -m app.backup_cli list`
- Backup now: `... exec api python -m app.backup_cli snapshot`
- Restore (the API must be stopped first):
  `docker compose --env-file deploy/.env -f deploy/docker-compose.yml stop api`
  `docker compose --env-file deploy/.env -f deploy/docker-compose.yml run --rm --no-deps api python -m app.backup_cli restore`
  `docker compose --env-file deploy/.env -f deploy/docker-compose.yml start api`
- Update: `git pull`, then `... up -d --build`.
- Copy backups off the VPS: set `BACKUP_DIR` to a mounted folder, or run
  `docker compose ... cp api:/data/backups ./backups` on a schedule.

## Cost (checked Dec 2026; prices can change)

- Small VPS: about 3-5 USD per month.
- Domain: about 10 USD per year.
- Caddy certificate: free.
- Cloudflare quick tunnel: free.
- Free app hosts looked at: Render free sleeps after 15 minutes and has no
  lasting disk on the free plan (paid from about 7 USD per month). Railway free
  has limited monthly usage and also sleeps. Not good for a shop server.

## Limits of this preparation

- No Docker on the dev PC, so `docker-compose.yml` was checked as YAML only,
  not run. The `Dockerfile` was not built.
- The proxy path (TRUSTED_PROXY_HOSTS) is covered by the backend tests.
  The full HTTPS chain was not tested on a real host yet.
