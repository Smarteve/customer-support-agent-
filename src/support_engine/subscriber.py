"""Receive temporary run notices and wake local SSE connections."""

import asyncio
import logging
import os
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)
RUN_NOTICE_PATTERN = "support:run:*"


class RunNoticeSubscription:
    def __init__(self, hub: "RunNoticeHub", run_id: UUID):
        self.hub = hub
        self.run_id = run_id
        self.changed = asyncio.Event()
        self.generation = hub.generation

    @property
    def healthy(self) -> bool:
        return self.hub.ready.is_set() and self.generation == self.hub.generation

    def close(self) -> None:
        listeners = self.hub.listeners.get(self.run_id)
        if listeners is not None:
            listeners.discard(self)
            if not listeners:
                del self.hub.listeners[self.run_id]


class RunNoticeHub:
    """Share one Redis subscription across this API process's SSE clients."""

    def __init__(self):
        self.ready = asyncio.Event()
        self.generation = 0
        self.listeners: dict[UUID, set[RunNoticeSubscription]] = {}

    def subscribe(self, run_id: UUID) -> RunNoticeSubscription:
        subscription = RunNoticeSubscription(self, run_id)
        self.listeners.setdefault(run_id, set()).add(subscription)
        return subscription

    def notify(self, run_id: UUID) -> None:
        for subscription in self.listeners.get(run_id, ()):
            # Notices coalesce. The database supplies all events after the saved cursor.
            subscription.changed.set()

    def connected(self) -> None:
        # Redis can acknowledge a new subscription after its own automatic reconnect.
        self.disconnected()
        self.ready.set()

    def disconnected(self) -> None:
        self.ready.clear()
        self.generation += 1
        for listeners in self.listeners.values():
            for subscription in listeners:
                subscription.changed.set()


async def listen_for_run_notices(hub: RunNoticeHub | None = None) -> None:
    """Wake matching clients without blocking FastAPI or querying the database."""
    while True:
        try:
            # A subscription waits for messages. Do not use the publisher's read timeout.
            async with Redis.from_url(
                os.environ.get("REDIS_URL", "redis://redis:6379/0"),
                socket_connect_timeout=3,
                decode_responses=True,
            ) as connection:
                async with connection.pubsub() as subscription:
                    await subscription.psubscribe(RUN_NOTICE_PATTERN)
                    async for message in subscription.listen():
                        if message["type"] == "psubscribe":
                            if hub is not None:
                                hub.connected()
                            logger.info(
                                "run_notice_subscriber_ready pattern=%s", RUN_NOTICE_PATTERN
                            )
                        elif message["type"] == "pmessage":
                            try:
                                run_id = UUID(message["channel"].removeprefix("support:run:"))
                            except ValueError:
                                logger.warning("run_notice_invalid_channel")
                                continue
                            logger.info("run_notice_received run_id=%s", run_id)
                            if hub is not None:
                                hub.notify(run_id)
        except RedisError as exc:
            if hub is not None:
                hub.disconnected()
            logger.warning("run_subscription_unavailable category=%s", type(exc).__name__)
            # Retry only the subscription. Saved progress stays in PostgreSQL.
            await asyncio.sleep(1)
