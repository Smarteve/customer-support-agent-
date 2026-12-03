# Customer Support Engine

[![CI](https://github.com/Smarteve/customer-support-agent-/actions/workflows/ci.yml/badge.svg)](https://github.com/Smarteve/customer-support-agent-/actions/workflows/ci.yml)

This is an event-driven customer support learning project. We will build the backend one step at a time. The event simulator and first webhook receiver are implemented. The receiver validates input and saves the event and a pending run in PostgreSQL. After commit, the receiver submits the saved run ID to RQ in Redis. A separate RQ worker runs a LangChain agent that uses Gemini and a customer-scoped, read-only order lookup tool. The worker saves the support reply and run status. It saves progress in `run_events` with each status change and publishes a Redis notice after commit. A FastAPI subscriber logs received run IDs. The authenticated SSE route replays saved history and streams new progress. A React progress dashboard at port 8082 submits messages and shows the saved reply and SSE progress. Additional mock services remain planned.

Keep all project files in [this repository](https://github.com/Smarteve/customer-support-agent-). Run commands from the checkout root. There is no nested `repository/` folder.

## Event simulator

Install Python 3.12 or later and uv. Then run:

```bash
uv sync
cp .env.example .env
uv run python -m support_engine.simulator --help
```

Start the receiver on port 8080 and the separate worker. The worker needs your Gemini API key. Load it in this terminal without displaying it:

```bash
read -rsp "Gemini API key: " GOOGLE_API_KEY
printf '\n'
export GOOGLE_API_KEY
docker compose up --build -d --wait api worker
```

Compose passes `GOOGLE_API_KEY` to the worker container. The key stays in this terminal session. Repeat the prompt in a new terminal before you start or recreate the worker. Do not add the key itself to this repository.

Open [API documentation](http://localhost:8080/docs). The request and response models appear there. The database starts first. Alembic applies the schema before the API starts. For a host API process, supply `DATABASE_URL` for reachable PostgreSQL and run `uv run alembic upgrade head` first.

Send one event from your computer:

```bash
uv run python -m support_engine.simulator --base-url http://localhost:8080
```

Change the input with `--message` and `--customer-id`. Set the network timeout with `--timeout`.

The simulator uses HTTPX to send one signed `support.message_received` event. It prints the queue receipt and stops. It signs and sends the exact same request bytes. A failed request produces a nonzero exit code.

A successfully queued request returns HTTP 202:

```json
{"event_id": "demo_...", "status": "queued", "run_id": "...", "run_status": "pending", "job_id": "run-..."}
```

This confirms the database commit and RQ submission. A matching duplicate reuses the run and queued job. The worker changes the run from `pending` to `running`, then to `completed` after its test operation. The receipt is a submission snapshot; the worker can finish before you read it. Different content under the same sender and event ID returns HTTP 409.

The simulator retains its `httpx-sse` client for the later progress-streaming step. The API provides a run-status route. The SSE route streams saved progress.

The expected API contract is:

| Request | Purpose |
| --- | --- |
| `POST /webhooks/support` | Implemented: commit the input and pending run, enqueue its ID, then return HTTP 202. |
| `GET /runs/{run_id}/events` | Implemented: replay and stream saved progress with operator authentication. |
| `GET /runs/{run_id}` | Implemented: read the saved run ID, status, and creation time with operator authentication. |

Read the implementation in this order:

1. `src/support_engine/schemas.py`: `SupportEvent` defines the input. `WebhookReceipt` defines the reply. Unknown fields are rejected. The event timestamp must include a timezone.
2. `src/support_engine/security.py`: the signature covers the timestamp and exact request bytes. The permitted clock difference is 300 seconds.
3. `src/support_engine/database.py`: `Event` and `Run` define the persistent records.
4. `src/support_engine/repository.py`: one transaction saves the event and pending run.
5. `src/support_engine/messaging.py`: `enqueue_run()` submits the saved run ID to RQ.
6. `src/support_engine/api.py`: the route calls `save_event()` first, then `enqueue_run()`.
7. `src/support_engine/worker.py`: a separate RQ process consumes JSON jobs.
8. `src/support_engine/jobs.py`: the job claims the run and logs its saved event type.

Invalid signatures or sender keys return HTTP 401. Invalid JSON or event fields return HTTP 422. Database or queue errors return HTTP 503. A queue error includes the saved run ID because the database transaction has already committed. See [queue submission and manual retry](docs/queue.md). `schema_version` must be integer 1. `event_type` must be `support.message_received`.

The `.env` file supplies `WEBHOOK_KEY_ID`, `WEBHOOK_SECRET`, and `OPERATOR_TOKEN`. The receiver and simulator must use matching webhook values. The status route requires `Authorization: Bearer <OPERATOR_TOKEN>`. Compose passes this setting to the API. Keep `.env` untracked. The script defaults to `http://localhost:8080`; `API_BASE_URL` or `--base-url` can select another address.

To run the simulator in Docker:

```bash
docker compose run --build --rm simulator
```

The container targets `http://api:8080`. Start the API first with the command above. Set `SIMULATOR_API_BASE_URL` in `.env` to select another server. The script runs only one event per command.

## Read run status

Use the run ID from the webhook receipt. Replace both placeholders:

```bash
curl -H 'Authorization: Bearer YOUR_OPERATOR_TOKEN' \
  http://localhost:8080/runs/YOUR_RUN_UUID
```

The response contains `run_id`, `status`, and `created_at`. It reads the current PostgreSQL record. It does not include customer input, progress history, or an agent response. `completed` currently means that the worker finished its test operation.

Missing or invalid credentials return HTTP 401. An unknown run returns HTTP 404. An invalid UUID returns HTTP 422. A database failure returns HTTP 503. The route uses the single configured operator token; it does not provide tenant-specific access control. The simulator still stops after its queue receipt.

## Stream run progress

Use the run ID from the simulator receipt:

```bash
curl -N -H 'Authorization: Bearer YOUR_OPERATOR_TOKEN' \
  http://localhost:8080/runs/YOUR_RUN_UUID/events
```

The route subscribes before replay. It reads new saved progress when Redis notices arrive. To resume, send `Last-Event-ID` with the last received event ID. Finished streams close after their terminal event. Unfinished streams close after approximately 60 seconds so clients can reconnect and recover missed notices. The simulator still stops after its receipt. See [SSE delivery and reconnect](docs/sse.md).

## Progress tracker dashboard

Start the local dashboard with the API and worker:

```bash
docker compose up --build -d --wait api worker dashboard-backend progress-dashboard
```

Open [localhost:8082](http://localhost:8082). Enter a customer message and click **Start run**. The progress dashboard submits it, then tracks the new run through SSE.

The `progress-dashboard` service serves the React page. It sends API requests to the `dashboard-backend` service, which signs the webhook and adds the operator token. Both credentials stay on the server. The worker checks the read-only local fixtures in `src/support_engine/mock_services.py`. Try `ORD-1001` with the default customer ID `customer_17`. If the message has no order ID or the order belongs to a different customer, the worker returns a safe prompt or not-found reply. The worker does not contact a real order service or change an order.

## Design explorer

Start the static explorer:

```bash
docker compose up -d --wait explorer
```

Open [localhost:8081](http://localhost:8081). The explorer shows the proposed architecture and illustrative simulations. It is not a live operator dashboard.

You can also open `visualization/project-explorer.html` directly in a browser.

## Checks

```bash
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -q
```

The same checks can run in Docker with `make check` and `make test`. Host-only tests use mock HTTP responses and an in-process FastAPI client. Database and queue tests run through Compose with PostgreSQL and Redis. No paid model is needed.

See [the database schema and inspection commands](docs/database.md). Existing Docker data volumes are preserved.

## Project materials

- [System design](docs/design.md)
- [Implementation status](docs/implementation-status.md)
- [Explorer source](visualization/README.md)
- [Existing knowledge base](knowledge-base/README.md)

Update learning notes only when requested. Keep personal Obsidian edits outside generated project changes.
