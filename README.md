# Pulse

Pulse is a label-driven Docker Compose control plane for a self-hosted homelab. It is written in [Blood](https://github.com/anomalyco/blood), with `pkg/http` on the backend and a `pkg/ui` WebAssembly frontend.

Docker Engine and the stacks directory are the source of truth. Pulse does not use a database.

## Features

- Launcher for containers labeled `pulse.enable=true` (alias `homelab.enable=true`), with name, category, description, VPN, and URL labels
- Discovery of unlabeled containers, plus a Stacks view that groups Compose projects and standalone containers
- Catalog of Compose templates and modules, with search, category filters, multi-select install, and project links
- Custom Apps with local Dockerfile builds or CI image deploys, env secrets, logs, rollback, and deploy-token rotation
- Optional Nginx Proxy Manager sync for an app domain
- Gluetun VPN status, settings, and per-stack routing derived from Docker inspect
- Host sidebar with the runtime hostname plus live CPU, memory, and disk stats
- Credentials view with masked secrets, Reveal, and Copy
- Read-only mode for a side-by-side install that must not mutate Docker

## Quick start

Build and start the stack with Docker Compose. Put Gluetun and other secrets in a local `.env` file and do not commit that file.

```sh
docker compose -f compose.core.yml --env-file .env up -d --build
```

`compose.core.yml` starts Caddy, Gluetun, and Pulse. Pulse mounts the Docker socket and reads host stats from the mounted hostname and, when configured, the host root. Open the port published by the Compose file.

For local development without Docker:

```sh
./scripts/build.sh
PULSE_MODE=mock PULSE_PORT=8080 ./pulse
```

Then open `http://127.0.0.1:8080`.

## Configuration

| Variable | Purpose |
|---|---|
| `PULSE_MODE` | `live`, `mock`, or `fixture`. Live is the default when the Docker socket is reachable |
| `PULSE_READONLY` | When `true`, mutating API routes return 403 |
| `PULSE_PORT` | Listen port. Default `8080` |
| `PULSE_HOST_NAME` | Optional sidebar hostname override |
| `PULSE_HOST_ROOT` | Host root mounted into the container, used for hostname and live stats |
| `PULSE_STACKS_DIR` | Compose stacks directory |
| `PULSE_CATALOG_DIR` | Catalog templates. Default `./catalog` |
| `PULSE_APPS_DIR` | Custom app state. Default `/data/apps` when that directory exists |
| `PULSE_DATA_ROOT` | App data root |
| `MEDIA_ROOT` | Media disk shown in host stats when the path exists |
| `BASE_DOMAIN` | Domain suffix for Caddy labels. Default `lab.arpa` |
| `GLUETUN_CONTROL_URL` | Gluetun control API. Default `http://gluetun:8000` |
| `PULSE_VPN_ENV` | VPN env file. Default is the stacks parent plus `.env` |
| `PULSE_CORE_COMPOSE` | Compose file used to recreate Gluetun |
| `PULSE_TAILSCALE_DOMAIN` | MagicDNS suffix for apps with Tailscale Serve, for example `example.ts.net` |
| `PULSE_IMAGE_NAMESPACE` | Registry namespace for CI image snippets. Default `ghcr.io/<owner>` |
| `PULSE_NPM_URL`, `PULSE_NPM_EMAIL`, `PULSE_NPM_PASSWORD`, `PULSE_NPM_CERT_ID` | Optional Nginx Proxy Manager sync |
| `PULSE_LOCAL_HTTPS` | Prefer `https://` for app domains |
| `PULSE_JELLYFIN_URL`, `PULSE_JELLYFIN_API_KEY` | Optional Jellyfin stats |
| `PULSE_SONARR_URL`, `PULSE_SONARR_API_KEY` | Optional Sonarr stats |
| `PULSE_RADARR_URL`, `PULSE_RADARR_API_KEY` | Optional Radarr stats |
| `PULSE_PROWLARR_URL`, `PULSE_PROWLARR_API_KEY` | Optional Prowlarr stats |
| `PULSE_QBITTORRENT_URL`, `PULSE_QBITTORRENT_USERNAME`, `PULSE_QBITTORRENT_PASSWORD` | Optional qBittorrent stats |
| `PULSE_PORTAINER_PASSWORD_FILE` | Portainer admin password file. Default `/host/portainer-admin-password` |
| `PULSE_UPDATE_INTERVAL` | Registry poll interval. Default `5m` |
| `PULSE_UPDATE_QUIET_HOURS` | Optional local quiet window such as `19:00-02:00`. During quiet hours Pulse detects updates but does not apply them. Manual **Update now** still runs. Default unset |
| `PULSE_SELF_UPDATE` | When `true`, Pulse may update itself through a short-lived helper container. Default off |
| `PULSE_UPDATE_HEALTH_TIMEOUT` | Seconds to wait for health after recreate. Default `60` |
| `PULSE_STALE_AFTER` | Seconds before a missing worker heartbeat makes `/health` return 503. Also the startup grace window. Default `120` |
| `PULSE_GHCR_TOKEN` | Optional GHCR token for private packages. Never logged |
| `PULSE_NTFY_URL`, `PULSE_NTFY_TOPIC`, `PULSE_NTFY_TOKEN` | Optional ntfy notify URL, topic, and token. Token is never logged |

The sidebar hostname is `PULSE_HOST_NAME` when set, otherwise the mounted host `/etc/hostname` (`$PULSE_HOST_ROOT/etc/hostname` or `/host/etc/hostname`), otherwise the container hostname from `gethostname`. CPU, memory, and disk come from live host stats.

Custom Apps persist to `$PULSE_APPS_DIR/apps.json` with `0600` permissions. An app domain such as `garden.home.arpa` opens as `http://<domain>`, or `https://<domain>` when HTTPS is configured. `PUT /api/apps/:slug/domain` saves that value.

Config reads redact keys matching `*PASS*`, `*SECRET*`, `*TOKEN*`, `*KEY*`, `*AUTH*`, `*WG_*`, and `*OPENVPN_*`. VPN config reads report whether secrets are set and never echo the secret values.

## Image

GitHub Actions builds `linux/amd64` from the same `Dockerfile` and `CMD ["pulse"]` the live host runs today, then pushes:

- `ghcr.io/seanmccay/pulse-homelab:main`
- `ghcr.io/seanmccay/pulse-homelab:sha-<shortsha>`

The image carries OCI `source` and `revision` labels. Pull it instead of building on the host:

```yaml
  pulse:
    image: ghcr.io/seanmccay/pulse-homelab:main
    container_name: pulse
    restart: unless-stopped
    environment:
      PULSE_MODE: live
      PULSE_UPDATE_INTERVAL: 5m
      PULSE_SELF_UPDATE: "false"
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - /srv/homelab/stacks:/srv/homelab/stacks
      - /srv/homelab/compose.core.yml:/srv/homelab/compose.core.yml:ro
      - /srv/homelab/data/apps:/data/apps
```

Keep `PULSE_CORE_COMPOSE` pointing at the live compose file so a self-update helper can run `docker compose -f <live compose> up -d --no-deps pulse`. Mount the Pulse stack directory read-write for stack compose files only if it is not already writable: `compose.live.yml` and `compose.core.yml` already mount `/srv/homelab/stacks` without `:ro`. The helper mounts the directory that contains the live Pulse compose file read-write so a failed health check can rewrite the previous digest. Helper failures are written to `$PULSE_APPS_DIR/self-update-helper.log`. The image includes `tzdata`, so a host `/usr/share/zoneinfo` mount is optional. The image starts Pulse under `tini`, so health-check processes are reaped. Do not also set `init: true` in compose, because Docker's init would sit in front of `tini`.

## Auto-update

The Updates view stores per-stack and per-app settings in `$PULSE_APPS_DIR/updates.json`: `auto_update` plus the tracked image ref, for example `ghcr.io/seanmccay/garden-tracker:main`. Every `PULSE_UPDATE_INTERVAL`, Pulse resolves the remote manifest digest through the registry v2 API and compares it with the running container `RepoDigests`. Public GHCR packages use an anonymous bearer token. Set `PULSE_GHCR_TOKEN` for private packages.

On change Pulse pulls the tag, recreates only that service with `docker compose up -d --no-deps <svc>`, waits for container health or an HTTP check, and rolls back to the previous digest if the new container stays unhealthy. Stack compose commands run with a sanitized environment (`PATH`, `HOME`, `DOCKER_HOST`) so Pulse's own `MEDIA_ROOT` and other variables do not override the stack `.env`. If the service image is digest-pinned, Pulse rewrites only that `image:` line to the new digest and restores the previous digest on rollback. History records time, ref, old→new digest, and result. When ntfy is configured, Pulse sends `Updated <app> to sha-xxxx` or `Update failed, rolled back`.

Pulse cannot safely recreate itself in-process. Self-update is opt-in (`PULSE_SELF_UPDATE=true`). Pulse launches a short-lived helper from the current Pulse image with the Docker socket mounted; the helper pulls, recreates `pulse`, waits for health, rolls back on failure, and exits. Leave self-update off unless the live compose file already uses the GHCR image.

## CI

`.github/workflows/ci.yml` runs on pull requests and pushes: `blood check`, unit tests, `./scripts/build.sh`, and the headless browser QA suite (`./scripts/qa/run.sh`) against mock and fixture backends.

`.github/workflows/image.yml` runs on push to `main` and manual dispatch. It builds with Buildx, caches through GHA, and pushes to GHCR with `GITHUB_TOKEN` (`packages: write`).

## Modes

| Mode | When | Behavior |
|---|---|---|
| `PULSE_MODE=live` | Default if `/var/run/docker.sock` is reachable | Reads Docker Engine and manages `PULSE_STACKS_DIR` |
| `PULSE_READONLY=true` | Optional live guard | Reads containers, logs, stats, and VPN; mutating routes return 403 |
| `PULSE_MODE=mock` | Forced, or automatic if the socket is missing | In-memory sample stacks with simulated actions |
| `PULSE_MODE=fixture` | Local QA | Fixture `sb-*` containers with image digests, warnings, and a failing restart |

`compose.test.yml` is a read-only side-by-side stack. It publishes Pulse on `8445` and mounts the host root at `/host` so the sidebar can read live CPU, memory, and disk.

## Development

Blood 0.0.25 or newer, Clang 16+, and `wasm-ld` are required.

```sh
curl -fsSL https://raw.githubusercontent.com/anomalyco/blood/v0.0.25/tools/install/install.sh | sh -s -- --version 0.0.25
./scripts/build.sh
```

`./scripts/build.sh` runs `blood check`, the unit tests, the native backend build, and the UI WASM build. It resolves Blood from `$BLOOD_BIN`, then `blood` on `PATH` when it reports `0.0.25` or newer, then the newest `~/.blood/toolchains/v*/bin/blood` that is `0.0.25` or newer.

The UI is Blood `pkg/ui` WASM. The Wasm surface has zero imports, so `web/app.js` fetches the JSON API and injects it through `pulse_set_json` / `pulse_take_action`. `GET /api/events` returns a buffered SSE snapshot; the UI polls every 0.8s because the HTTP handler cannot hold a long-lived event stream.

### Tests

```sh
blood test --all-reaching
```

### Browser QA

```sh
./scripts/qa/run.sh
```

The harness builds Pulse if needed, starts mock mode and the fixture, then click-through tests Launcher, Apps, Stacks, Catalog, VPN settings, Credentials, and the compose reader. Screenshots land in `PULSE_QA_OUT` when set; otherwise the harness uses `/opt/cursor/artifacts` when that directory is writable, then `./qa-out`, then `/tmp/pulse-qa-out`.

## API

`GET /health` · `GET /api/overview` · `GET /api/service-stats` · `GET|POST /api/apps` · `PATCH|DELETE /api/apps/:slug` · `PUT /api/apps/:slug/domain` · `POST /api/apps/:slug/deploy` · `POST /api/apps/:slug/rollback` · `POST /api/apps/:slug/action` · `POST /api/apps/:slug/rotate-token` · `GET /api/apps/:slug/logs` · `GET /api/stacks` · `POST /api/stacks/:id/action` · `GET|PUT /api/stacks/:id/config` · `GET /api/stacks/:id/credentials` · `GET /api/credentials` · `GET /api/catalog` · `POST /api/catalog/:id/install` · `POST /api/catalog/install` · `DELETE /api/stacks/:id` · `GET /api/containers/:id/logs` · `GET /api/system/stats` · `GET /api/vpn/status` · `GET|PUT /api/vpn/config` · `POST /api/vpn/restart` · `GET /api/updates` · `PUT /api/updates/:id` · `POST /api/updates/check` · `POST /api/updates/:id/apply` · `GET /api/events`

## License

Pulse is released under the MIT License. See [LICENSE](LICENSE).
