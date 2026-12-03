from langchain.agents import create_agent
from langchain_google_genai import ChatGoogleGenerativeAI

from support_engine.agent_tools import make_order_lookup_tool


def make_agent(customer_id: str):
    model = ChatGoogleGenerativeAI(model="gemini-3.5-flash-lite")

    return create_agent(
        model=model,
        tools=[make_order_lookup_tool(customer_id)],
        system_prompt="Answer order questions using the order lookup tool.",
    )
