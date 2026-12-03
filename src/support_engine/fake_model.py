"""Small deterministic chat model for local runs and worker tests."""

import re
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult


class FakeSupportModel(BaseChatModel):
    """Call the order tool when a message contains an order ID, then answer."""

    @property
    def _llm_type(self) -> str:
        return "fake-support-model"

    def bind_tools(self, tools: Any, *, tool_choice: str | None = None, **kwargs: Any):
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        tool_result = next(
            (message for message in reversed(messages) if isinstance(message, ToolMessage)), None
        )
        if tool_result is not None:
            content = str(tool_result.content)
            if "'found': True" in content or '"found": true' in content.lower():
                reply = (
                    "I found your order. The lookup result has its current status "
                    "and delivery estimate."
                )
            else:
                reply = (
                    "I could not find that order for your account. "
                    "Please check the order number."
                )
            response = AIMessage(content=reply)
        else:
            user_message = next(
                (message for message in reversed(messages) if message.type == "human"), None
            )
            order_match = (
                re.search(
                    r"\bORD-[A-Za-z0-9-]+\b", str(user_message.content), re.IGNORECASE
                )
                if user_message
                else None
            )
            if order_match:
                response = AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "lookup_customer_order",
                            "args": {"order_id": order_match.group().upper()},
                            "id": "fake-order-lookup-1",
                            "type": "tool_call",
                        }
                    ],
                )
            else:
                response = AIMessage(
                    content="Please share your order number so I can check its status."
                )
        return ChatResult(generations=[ChatGeneration(message=response)])
