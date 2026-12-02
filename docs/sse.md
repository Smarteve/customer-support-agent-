# Saved progress through SSE

Server-Sent Events (SSE) sends messages through one open HTTP response. The client sends `GET /runs/{run_id}/events`. It must include `Authorization: Bearer <OPERATOR_TOKEN>`. The route uses the same single operator token as the status route.

## Delivery path

1. The worker commits the run status and its `run_events` row in one PostgreSQL transaction.
2. The worker publishes a notice to `support:run:<run UUID>` through Redis Pub/Sub.
3. FastAPI receives the notice through its shared subscriber.
4. FastAPI wakes the SSE clients for that run.
5. Each client stream reads saved events after its last sent ID and sends them in order.

One subscriber serves each API process. Each client has a local signal. Multiple notices can set the same signal. The stream still reads all saved events after its cursor. It does not depend on the number or content of notices.

## Subscribe before replay

The route checks the run and any supplied cursor. It then waits for Redis to acknowledge the subscription and registers its local listener. Only then does it read saved history. A notice received during replay stays available for the next read.

Database sessions close after each read. Blocking database calls run in a thread pool. No database transaction stays open while a stream waits. History is read in batches of 100 rows.

The response uses `Content-Type: text/event-stream`, `Cache-Control: no-cache`, and `X-Accel-Buffering: no`.

## Event format

```text
id: 42
event: run.started
data: {"sequence":42,"run_id":"...","type":"run.started","created_at":"...","details":{}}

```

A blank line ends each message. The `id` and `sequence` values are the saved `run_events.id`. They can have gaps. They are not a separate counter for each run. `event` and `type` contain the saved event type. JSON escapes line breaks in details.

The stream closes after `run.completed`, `run.failed`, or `run.escalated`. A terminal run with no remaining history also closes. Existing runs from before the progress migration can have no history. Read `GET /runs/{run_id}` for their current status. A completed run still means that the current worker test operation finished.

## Reconnect and missed notices

The client stores the last received event ID. On reconnect, it sends that ID in the `Last-Event-ID` header. The route returns events with greater IDs for the same run. Omit the header, or send `0`, to read all history.

Redis Pub/Sub does not save notices. A subscriber disconnect can lose notices. A worker can also stop after the PostgreSQL commit but before publication. Saved history survives both cases.

A Redis subscription failure closes affected streams. A new Redis subscription acknowledgement also invalidates existing streams, including after Redis reconnects internally. Clients reconnect and replay saved history. The subscriber alone does not provide replay.

Idle streams send heartbeat comments every 15 seconds. Heartbeats do not query PostgreSQL. Unfinished streams close after approximately 60 seconds. Reconnecting then recovers history if a notice was lost without a detected disconnect. A slow client can delay writes and closure. There is no routine database polling and no PostgreSQL NOTIFY.

The server sends `retry: 1000` as a suggested reconnect delay in milliseconds. A client using streaming `fetch()` must implement reconnect and preserve `Last-Event-ID` itself. The browser's native `EventSource` cannot set our bearer header. Keep tokens out of URLs. Clients should stop reconnecting after a terminal event. If a stream closes without one, read the status route or reconnect with the saved cursor.

## Errors

| Condition | HTTP status before streaming starts |
| --- | --- |
| Missing or invalid operator credentials | 401 |
| Run does not exist | 404 |
| Invalid UUID or invalid numeric cursor | 422 |
| Nonzero cursor does not belong to this run, including an unknown ID | 400 |
| Database unavailable or Redis subscription not ready within three seconds | 503 |

If a database read fails after HTTP headers were sent, FastAPI logs the failure and closes the stream. It cannot replace the response status at that point. The client can reconnect. Client disconnect and stream completion release the local listener.

## Try the route

Start the API and worker. Submit an event with the simulator and copy its run ID. The simulator still stops after its receipt.

```bash
docker compose up --build -d --wait api worker
docker compose run --rm simulator
```

Replace the token and run ID below. `-N` disables curl output buffering.

```bash
curl -N -H 'Authorization: Bearer YOUR_OPERATOR_TOKEN' \
  http://localhost:8080/runs/YOUR_RUN_UUID/events
```

For a finished run, the route replays history and closes. To resume after a saved event, replace the ID:

```bash
curl -N -H 'Authorization: Bearer YOUR_OPERATOR_TOKEN' \
  -H 'Last-Event-ID: YOUR_SAVED_EVENT_ID' \
  http://localhost:8080/runs/YOUR_RUN_UUID/events
```

Curl does not implement the reconnect policy. Reissue the command with the last received ID if the run is unfinished. The React dashboard remains a later milestone.
