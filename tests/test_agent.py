import pytest
from pydantic import ValidationError

from support_engine.agent import make_agent
from support_engine.agent_tools import make_order_lookup_tool


def test_fake_agent_uses_customer_scoped_order_tool(monkeypatch):
    monkeypatch.setenv("SUPPORT_ENGINE_MODEL", "fake")
    agent = make_agent("customer_17")

    state = agent.invoke({"messages": [{"role": "user", "content": "Where is ORD-1001?"}]})

    assert "found your order" in state["messages"][-1].content


def test_fake_agent_does_not_find_another_customers_order(monkeypatch):
    monkeypatch.setenv("SUPPORT_ENGINE_MODEL", "fake")
    agent = make_agent("customer_17")

    state = agent.invoke({"messages": [{"role": "user", "content": "Where is ORD-1002?"}]})

    assert "could not find that order" in state["messages"][-1].content


@pytest.mark.parametrize(
    "arguments",
    [
        {"order_id": "not-an-order"},
        {"order_id": "ORD-1001", "customer_id": "customer_23"},
    ],
)
def test_order_lookup_rejects_invalid_arguments(arguments):
    tool = make_order_lookup_tool("customer_17")

    with pytest.raises(ValidationError):
        tool.invoke(arguments)
