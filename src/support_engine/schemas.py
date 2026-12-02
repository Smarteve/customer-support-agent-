"""The customer event and the receiver's acknowledgement."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

Identifier = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^\S+$")]


class CustomerMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=10_000, pattern=r"\S")


class SupportEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(strict=True, ge=1, le=1)
    event_id: Identifier
    event_type: Literal["support.message_received"]
    occurred_at: AwareDatetime
    source: Identifier
    conversation_id: Identifier
    customer_id: Identifier
    message: CustomerMessage


class WebhookReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: Identifier
    status: Literal["saved", "queued"] = "saved"
    run_id: UUID
    run_status: Literal["pending", "running", "completed", "failed", "escalated"]
    job_id: str | None = None


class RunSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID
    status: Literal["pending", "running", "completed", "failed", "escalated"]
    created_at: AwareDatetime
    result: dict | None = None
