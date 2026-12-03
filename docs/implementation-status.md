# Implementation status

Updated: 2 December 2026

The project is being rebuilt step by step for learning. The previous backend implementation was removed from the working tree. Its code remains available in Git history.

## Implemented

- A FastAPI `POST /webhooks/support` route with Pydantic input and response schemas.
- Raw-body signature checks, sender-key validation, and a 300-second timestamp window.
- PostgreSQL `events` and `runs` tables, applied by an Alembic migration.
- One transaction saves the input and its pending run. The receiver then submits the run ID to RQ in Redis.
- HTTP 202 confirms submission and includes `status: queued`, `run_id`, `run_status`, and `job_id`.
- Stable RQ job IDs and `unique=True` reuse an existing matching queued job.
- Duplicate input returns the existing run. Changed content under the same sender and event ID returns HTTP 409.
- Database failures return HTTP 503. No success receipt is returned before commit. Queue errors return HTTP 503 with the saved run ID. Manual retry reuses the original event and run.
- HTTP 401 for invalid webhook credentials and HTTP 422 for invalid event data.
- A command-line simulator in `src/support_engine/simulator.py`.
- One signed customer-message event per command.
- HTTPX for HTTP requests and `httpx-sse` for complete SSE events.
- Options for the message, customer ID, server address, and network timeout.
- Receipt handling for the first receiver step. The simulator stops after the receipt.
- Future status/SSE handling remains in the simulator. Failed requests or runs produce nonzero exits.
- Tests with mock HTTP responses, including multiline SSE, heartbeat comments, invalid stream content types, HTTP errors, and final outcomes.
- A static architecture explorer with a vertical main path and horizontal calls.
- Docker targets and CI for the receiver, simulator, tests, and code checks.

- A separate RQ worker service with JSON jobs and a Redis connection configured for blocking reads.
- Conditional run claims prevent simultaneous processing of the same pending run. The worker loads the saved customer message and ID, invokes a LangChain agent backed by Google Gemini, and provides a read-only order lookup tool scoped to that customer. It saves the final reply and result on the run.
- The worker commits `run.started` with the running status. Callback handlers save `model.requested`, `model.completed`, `tool.started`, and `tool.completed` as those calls happen. These events do not include prompts, tool arguments, or tool results. It then commits `run.completed` with the saved result or `run.failed` after an execution error. It publishes a Redis Pub/Sub notice after each event commit.
- Tests execute real RQ jobs in a separate worker process.

- A `run_events` table with ordered progress for each run. Status changes and their progress rows commit together. Tests cover rollback when a progress insert fails.

- `GET /runs/{run_id}` reads the saved run ID, status, and creation time. It requires an operator bearer token and handles missing runs and database errors.

- Worker progress notices through Redis Pub/Sub after commit. A FastAPI background subscriber logs the received run IDs, reconnects after Redis errors, and closes on shutdown.

- `GET /runs/{run_id}/events` replays saved history and streams updates with operator authentication. It registers listeners before replay, supports Last-Event-ID, and releases listeners after disconnect. Heartbeats do not query the database. Unfinished streams close after approximately 60 seconds for reconnect recovery. See [SSE delivery](sse.md).

- A local React progress dashboard at port 8082. It reads a run snapshot and connects to SSE with bearer authentication and reconnect replay. It submits a synthetic customer message and automatically tracks the returned run. The dashboard-backend keeps credentials out of browser code.

## Not implemented

The order lookup uses local fixtures in `mock_services.py`. The model integration requires `GOOGLE_API_KEY` unless `SUPPORT_ENGINE_MODEL=fake` selects the deterministic local model. External enterprise APIs, write actions, LangGraph, refunds, and customer-message submission from the dashboard are not implemented.

The simulator submits an event and prints its saved run ID. Matching duplicates reuse that run. The worker claims a pending run and runs the model/tool flow. Completed means that the agent returned a response, not that an operator verified that the response resolved the customer request. The simulator prints the queue receipt and stops. The API port is 8080. The explorer uses host port 8081.

The proposed architecture remains in `docs/design.md`. Existing knowledge-base notes have not been regenerated or synchronized. Older implementation claims in those notes refer to the previous starter, not this working tree.

Removing the backend source does not delete existing Docker database volumes.

The new PostgreSQL service uses the `event-store-data` volume. Previous starter volumes are not modified. See [database schema](database.md) for fields, constraints, and inspection commands.

Queue submission is implemented in `messaging.enqueue_run`. The separate worker calls `jobs.process_run`. Failed jobs and runs left running after a process crash need manual recovery. See [queue submission and manual retry](queue.md).
