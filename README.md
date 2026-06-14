# OpsDesk

OpsDesk is a self-hosted workspace for SSH, Linux server monitoring, HTTP availability checks, and webhook debugging. It runs as a single-operator application with a browser UI, an API, and a background worker.

## Features

| Area | Capabilities |
| --- | --- |
| Overview | Server and endpoint status, worker heartbeat, recent webhook activity, and incident summaries |
| SSH | Saved connections, pinned host keys, encrypted passwords or private keys, browser terminals, and reusable single-line commands |
| Linux monitoring | CPU, RAM, root filesystem utilization, one-minute load average, uptime, and chart history |
| HTTP monitoring | Configurable poll intervals and expected status codes, response timings, verified TLS certificate expiration, and incident history |
| Webhook inspection | Token-protected endpoints, live request history, method and content-type filters, redacted headers, payload downloads, and replay delivery history |
| Alerts and settings | In-app incidents with acknowledgement and automatic recovery, configurable thresholds, and retention settings |
| Observability | Prometheus metrics and an optional provisioned Grafana dashboard |

## Screenshots

These screenshots use an isolated test fixture. The SSH test server supplies sample Linux readings. The HTTP checks and webhook capture and replay traffic are from live local requests.

![OpsDesk overview in dark mode](docs/overview-dark.png)

![Webhook request history in light mode](docs/webhooks-light.png)

## Run with Docker Compose

1. Copy `.env.example` to `.env`. Generate a strong database password and use it for both `POSTGRES_PASSWORD` and the password in `DATABASE_URL`. If the password contains URI-reserved characters, percent-encode them in the URL only.
2. Generate the operator password hash and encryption key. The command prompts for the password and prints two lines to copy into `.env`. Preserve the single quotes around the password hash.

   ```sh
   docker build -t opsdesk-backend:local ./backend
   docker run --rm -it opsdesk-backend:local python -m opsdesk.secrets_cli
   ```

3. Start the stack. Compose runs migrations before making the API and worker available.

   ```sh
   docker compose up --build -d --wait
   ```

4. Open <http://localhost:8080> and sign in with the password you selected.

The web service binds to loopback. For remote access, use an HTTPS reverse proxy on the host, set `APP_ORIGIN` to the exact public origin, and forward WebSocket upgrades. Configure HSTS on the HTTPS proxy once HTTPS is working on that hostname. Restrict operator access at the proxy or network layer when exposing webhook ingress to outside systems. Only `/hooks/*` needs to be reachable by webhook senders. The API and worker metrics ports are private to the Compose network.

### Windows desktop client

The Python desktop client uses PySide6 and Qt WebEngine to display the OpsDesk workspace in its own window. At `http://localhost:8080`, it reuses a ready instance or runs migrations and starts the local API and worker. Closing the window stops the backend it started.

Configure `.env` with the settings under **Local development** and start PostgreSQL and Redis. In `frontend/`, run `npm ci` and `npm run build`. From `backend/`, install and start the desktop client.

```powershell
uv sync --locked --extra desktop
uv run --locked --extra desktop python ../desktop/windows.py
```

To build a Windows x64 distribution, run the following from `backend/` with the frontend already built.

```powershell
uv run --locked --extra desktop --extra desktop-build pyinstaller --noconfirm --distpath ../desktop/dist --workpath ../desktop/build ../desktop/OpsDesk.spec
```

Keep the contents of `desktop\dist\OpsDesk` together. The executable can use the repository's `.env` when run from the build folder. For a standalone copy of the distribution, place the configured `.env` beside `OpsDesk.exe`. Startup diagnostics go to `%LOCALAPPDATA%\OpsDesk\backend.log`.

Use **Connection → Server address** for a remote HTTPS deployment or the Vite server at `http://localhost:5173`. Enter the server's configured `APP_ORIGIN`.

### Configuration

| Variable | Purpose |
| --- | --- |
| `APP_ORIGIN` | Exact browser origin with no trailing slash or explicit default port, for example `https://opsdesk.example.com`. HTTPS is required outside loopback. |
| `DATABASE_URL` | SQLAlchemy PostgreSQL URL using the `postgresql+asyncpg` scheme. |
| `POSTGRES_PASSWORD` | Password used to initialize the Compose database. |
| `REDIS_URL` | Redis URL used for sessions, rate limits, worker heartbeat, and live events. |
| `ADMIN_PASSWORD_HASH` | Argon2id hash from the operator setup command. Replacing the hash and restarting the API revokes existing browser sessions. |
| `ENCRYPTION_KEYS` | Comma-separated Fernet keys. The first key encrypts new data. All listed keys can decrypt stored data. |
| `SESSION_HOURS` | Absolute browser session lifetime, from 1 to 24 hours. Defaults to 8. |
| `WORKER_CONCURRENCY` | Maximum concurrent checks per worker, from 1 to 32. Defaults to 8. |
| `WORKER_METRICS_HOST` | Worker metrics bind address for native runs. Defaults to loopback. Compose binds to its private network. |
| `HTTP_ALLOWED_NETWORKS` | JSON array of CIDRs for intentional access to non-public HTTP destinations. Defaults to `[]`. |

To add Grafana and Prometheus, set `GRAFANA_ADMIN_PASSWORD` in `.env` and run the following command.

```sh
docker compose -f compose.yaml -f compose.observability.yaml up --build -d --wait
```

Open Grafana at <http://localhost:3000> as `admin` and select **OpsDesk runtime**. The dashboard shows API request rates, check results, check duration, and scrape health. Target-level readings are stored in PostgreSQL and displayed in OpsDesk.

### Configure your first targets

- **SSH server.** Obtain the server's OpenSSH public host key through a trusted channel, such as the provider console or an existing verified connection. Add the host, account, host key, and credential in **Servers**. Linux monitoring uses standard commands and `/proc` files on the server, with no agent installation. The SSH account can be unprivileged.
- **HTTP endpoint.** Add a URL and expected response status in **HTTP checks**. Attach it to a saved server if that relationship is useful. A check uses GET, measures time through response headers, and can open an incident for an unexpected status, connection failure, or approaching TLS expiry.
- **Webhook endpoint.** Copy the generated URL and one-time token from **Webhooks**. Configure the sender to include the token in `X-OpsDesk-Token`. For a test request, substitute the generated URL and token below.

  ```sh
  curl -X POST "$OPSDESK_WEBHOOK_URL" \
    -H "X-OpsDesk-Token: $OPSDESK_WEBHOOK_TOKEN" \
    -H "Content-Type: application/json" \
    --data '{"event":"integration.test"}'
  ```

  The inspector accepts bodies up to 256 KiB and retains the original bytes for inspection or replay. To replay, configure a destination on the endpoint and confirm the URL for each delivery.

## Architecture

```text
Browser and webhook senders
              |
             Caddy
              |
           FastAPI -------- Redis (sessions, rate limits, live events)
              |               |
          PostgreSQL ------ Worker ----> SSH and HTTP targets
```

FastAPI serves a same-origin REST API and two WebSocket endpoints. The event socket distributes lightweight Redis Pub/Sub signals. The UI refetches authoritative data from PostgreSQL after events and reconnects, with periodic refresh as a fallback. The terminal socket bridges xterm.js to an AsyncSSH PTY.

The worker claims due rows using PostgreSQL `FOR UPDATE SKIP LOCKED`, then runs bounded network checks outside the transaction. A lease allows abandoned work to be reclaimed. A lease token prevents an outdated result from overwriting a changed target. Each completed check writes the sample, target status, and incident transitions in one transaction. History queries use indexed time ranges and return the latest reading per time bucket to bound chart size.

An active incident is unique per target and rule. It resolves on a successful check for that rule. Acknowledgement records operator review. Alerts appear in the workspace. Monitoring and capture retention run in batches. Incident history is retained until its target is deleted.

## Security and operations

- The operator can manage every saved target in the instance. The session cookie is HTTP-only and SameSite Strict. HTTPS uses a Secure, host-only cookie with the `__Host-` prefix. Existing HTTPS sessions from earlier versions require a fresh sign-in. Mutations and WebSocket connections enforce the configured origin. Public intake requires a separate endpoint token.
- The sign-in limit is 12 requests per minute per proxy peer. The limit expires automatically and does not lock the operator account. Keep the login route restricted to trusted networks, or configure rate limiting by client address on an external proxy.
- The API enforces a 256 KiB body limit and a 10-second upload deadline for operator mutations and authorized webhook intake. Keep the API port private and terminate public HTTPS at the reverse proxy.
- SSH uses the saved host key and verifies it before presenting credentials. Terminals are operator-only, have a one-hour cap, and recheck the session during use. Prefer dedicated SSH accounts with the permissions each account requires.
- Fernet protects SSH credentials and webhook bodies at rest. Header names matching common secret fields are redacted. Other header values, the query string, and destination URLs are retained as metadata. Treat the database and backups as sensitive. Back up PostgreSQL and the encryption keys separately, and retain any key still needed to decrypt stored data.
- HTTP checks and replays vet DNS answers, connect to validated addresses, verify TLS, and disable redirects and proxy inheritance. A check reports expiry from the certificate on the connection that served the response. Keep private-network allowlists as narrow as possible. Use network egress controls for stricter isolation.
- Replays send the captured HTTP method, body, and supported content headers to the confirmed URL. A capture with ambiguous content type or unsupported content encoding remains available to inspect and download. Replays omit captured authentication headers, cookies, and query parameters. A delivery ID deduplicates submissions for the same capture and destination. OpsDesk records the attempt before sending it and never automatically retries an ambiguous delivery. A pending delivery whose API request was interrupted becomes **Unknown** during cleanup. Check the destination before manually replaying it again.
- Changing a webhook token invalidates the previous token. Ingress is rate-limited by endpoint and proxy peer. If the deployment has public traffic, configure a suitable per-client limit at the external proxy.
- During an upgrade, back up the database, rebuild the services, and allow the migration container to finish. The readiness endpoint checks PostgreSQL and Redis. Monitor backlog via stale targets, worker heartbeat, and check rates.

## Local development

Install Python 3.12, [uv](https://docs.astral.sh/uv/), Node.js 24, PostgreSQL 17, and Redis 7. In `.env`, point the database and Redis URLs at your local services and set `APP_ORIGIN=http://localhost:5173`.

From `backend/`, install dependencies and run the setup command if you still need a password hash and encryption key.

```sh
uv sync --locked --extra dev
uv run python -m opsdesk.secrets_cli
uv run alembic upgrade head
uv run uvicorn opsdesk.main:app --reload --reload-dir opsdesk --no-access-log --ws-max-size 65536
```

Run the worker separately from `backend/`:

```sh
uv run python -m opsdesk.worker
```

From `frontend/`, run Vite:

```sh
npm ci
npm run dev
```

The development proxy sends API, webhook, and WebSocket traffic on port 5173 to the API on port 8000. Set `OPSDESK_API` for a different API address.

### Checks

From `backend/`:

```sh
uv run ruff format --check .
uv run ruff check .
uv run mypy opsdesk
uv run pytest
```

Set `OPSDESK_TEST_DATABASE_URL` and `OPSDESK_TEST_REDIS_URL` to dedicated test services to enable the integration tests. The integration suite applies the migrations and exercises authentication, real SSH and HTTP fixtures, check claims, incident updates, webhook capture, and replay. Use a separate Redis database and PostgreSQL database from your development instances.

From `frontend/`:

```sh
npm run lint
npm run typecheck
npm run build
```

GitHub Actions runs the backend tests against PostgreSQL and Redis, audits the locked Python and npm dependencies, checks the frontend, and builds and smoke-tests the Compose stack.

## License

[MIT](LICENSE).
