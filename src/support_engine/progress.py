"""Persist redacted model and tool progress as it happens in the agent loop."""

from collections.abc import Callable
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from sqlalchemy.orm import Session

from support_engine.database import RunEvent, make_engine
from support_engine.messaging import publish_run_notice


class RunProgressCallback(BaseCallbackHandler):
    """Save observable step names without saving prompts, arguments, or results."""

    raise_error = True

    def __init__(
        self,
        run_id: UUID,
        session_factory: Callable[[], Session] | None = None,
        notice_publisher: Callable[[str], None] = publish_run_notice,
    ):
        self.run_id = run_id
        self.session_factory = session_factory
        self.notice_publisher = notice_publisher

    def _save(self, event_type: str, details: dict[str, Any] | None = None) -> None:
        if self.session_factory is not None:
            with self.session_factory() as session, session.begin():
                session.add(
                    RunEvent(run_id=self.run_id, event_type=event_type, details=details or {})
                )
        else:
            engine = make_engine()
            try:
                with Session(engine) as session, session.begin():
                    session.add(
                        RunEvent(run_id=self.run_id, event_type=event_type, details=details or {})
                    )
            finally:
                engine.dispose()
        self.notice_publisher(str(self.run_id))

    def on_chat_model_start(self, serialized: dict[str, Any], messages: Any, **kwargs: Any) -> None:
        self._save("model.requested")

    def on_llm_start(self, serialized: dict[str, Any], prompts: list[str], **kwargs: Any) -> None:
        self._save("model.requested")

    def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        self._save("model.completed")

    def on_llm_error(self, error: BaseException, **kwargs: Any) -> None:
        self._save("model.failed", {"error_type": type(error).__name__})

    def on_tool_start(
        self,
        serialized: dict[str, Any],
        input_str: str,
        *,
        inputs: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self._save("tool.started", {"tool": serialized.get("name", "unknown")})

    def on_tool_end(self, output: Any, **kwargs: Any) -> None:
        self._save("tool.completed")

    def on_tool_error(self, error: BaseException, **kwargs: Any) -> None:
        self._save("tool.failed", {"error_type": type(error).__name__})
