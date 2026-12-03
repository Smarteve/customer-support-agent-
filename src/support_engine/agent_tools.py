from langchain.tools import tool

from support_engine.mock_services import lookup_order


def make_order_lookup_tool(customer_id: str):
    @tool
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
