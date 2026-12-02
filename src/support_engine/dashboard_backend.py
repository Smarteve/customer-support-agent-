"""Local dashboard gateway. Keep webhook and operator secrets on the server."""

import json
import os
import time
from collections.abc import AsyncIterator
from uuid import UUID

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from support_engine.security import signature
from support_engine.simulator import build_event

API_BASE_URL = os.environ.get("API_BASE_URL", "http://api:8080").rstrip("/")
WEBHOOK_KEY_ID = os.environ.get("WEBHOOK_KEY_ID", "demo")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "local-webhook-secret-change-me")
OPERATOR_TOKEN = os.environ.get("OPERATOR_TOKEN", "local-operator-token-change-me")
app = FastAPI(title="Local support dashboard gateway", docs_url=None, redoc_url=None)


class StartRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=10_000, pattern=r"\S")
    customer_id: str = Field(default="customer_17", min_length=1, max_length=128, pattern=r"^\S+$")


def operator_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {OPERATOR_TOKEN}"}


@app.post("/runs")
async def start_run(request: StartRunRequest):
    event = build_event(request.message, request.customer_id)
    body = json.dumps(event).encode()
    timestamp = str(int(time.time()))
    headers = {
        "Content-Type": "application/json",
        "X-Webhook-Key-Id": WEBHOOK_KEY_ID,
        "X-Webhook-Timestamp": timestamp,
        "X-Webhook-Signature": signature(WEBHOOK_SECRET, timestamp, body),
    }
    try:
        async with httpx.AsyncClient(base_url=API_BASE_URL, timeout=10) as client:
            response = await client.post("/webhooks/support", content=body, headers=headers)
    except httpx.RequestError as exc:
        raise HTTPException(status_code=503, detail="Support API is unavailable") from exc
    return Response(
        content=response.content,
        status_code=response.status_code,
        media_type=response.headers.get("content-type", "application/json"),
    )


@app.get("/runs/{run_id}")
async def read_run(run_id: UUID):
    try:
        async with httpx.AsyncClient(base_url=API_BASE_URL, timeout=10) as client:
            response = await client.get(f"/runs/{run_id}", headers=operator_headers())
    except httpx.RequestError as exc:
        raise HTTPException(status_code=503, detail="Support API is unavailable") from exc
    return Response(
        content=response.content,
        status_code=response.status_code,
        media_type=response.headers.get("content-type", "application/json"),
    )


@app.get("/runs/{run_id}/events")
async def stream_run(
    run_id: UUID,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
):
    client = httpx.AsyncClient(base_url=API_BASE_URL, timeout=None)
    headers = operator_headers()
    if last_event_id is not None:
        headers["Last-Event-ID"] = last_event_id
    request = client.build_request("GET", f"/runs/{run_id}/events", headers=headers)
    try:
        upstream = await client.send(request, stream=True)
    except httpx.RequestError as exc:
        await client.aclose()
        raise HTTPException(status_code=503, detail="Support API is unavailable") from exc

    if upstream.status_code != 200:
        content = await upstream.aread()
        media_type = upstream.headers.get("content-type", "application/json")
        await upstream.aclose()
        await client.aclose()
        return Response(content=content, status_code=upstream.status_code, media_type=media_type)

    async def body() -> AsyncIterator[bytes]:
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(
        body(),
        status_code=upstream.status_code,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
