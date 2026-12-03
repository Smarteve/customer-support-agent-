from langchain.tools import tool
from pydantic import BaseModel, ConfigDict, Field

from support_engine.mock_services import lookup_order


class OrderLookupInput(BaseModel):
    """Validated arguments for the read-only customer order lookup."""

    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(pattern=r"^ORD-\d{4,}$", description="Order ID, for example ORD-1001")


def make_order_lookup_tool(customer_id: str):
    @tool(args_schema=OrderLookupInput)
    def lookup_customer_order(order_id: str) -> dict[str, object]:
        """Look up an order by its ID for the current customer."""
        order = lookup_order(order_id, customer_id)

        if order is None:
            return {"found": False}

        return {
            "found": True,
            "order": {
                "order_id": order["order_id"],
                "status": order["status"],
                "carrier": order["carrier"],
                "estimated_delivery": order["estimated_delivery"],
            },
        }

    return lookup_customer_order
