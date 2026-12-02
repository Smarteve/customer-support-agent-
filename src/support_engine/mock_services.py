"""Deterministic, read-only mock services for the support worker."""

from typing import TypedDict


class OrderRecord(TypedDict):
    order_id: str
    customer_id: str
    status: str
    carrier: str
    tracking_number: str
    estimated_delivery: str


ORDERS: dict[str, OrderRecord] = {
    "ORD-1001": {
        "order_id": "ORD-1001",
        "customer_id": "customer_17",
        "status": "in transit",
        "carrier": "ParcelPost",
        "tracking_number": "PP-784512",
        "estimated_delivery": "2026-12-05",
    },
    "ORD-1002": {
        "order_id": "ORD-1002",
        "customer_id": "customer_23",
        "status": "processing",
        "carrier": "ParcelPost",
        "tracking_number": "PP-912640",
        "estimated_delivery": "2026-12-07",
    },
}


def lookup_order(order_id: str, customer_id: str) -> OrderRecord | None:
    """Return a copied fixture only when it belongs to the requesting customer."""
    order = ORDERS.get(order_id.upper())
    if order is None or order["customer_id"] != customer_id:
        return None
    return dict(order)
