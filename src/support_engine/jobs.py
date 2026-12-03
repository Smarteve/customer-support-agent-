"""Process a support message with a local read-only order lookup."""

import logging
import re
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from support_engine.agent import make_agent
from support_engine.database import Event, Run, RunEvent, make_engine
from support_engine.messaging import publish_run_notice
from support_engine.mock_services import lookup_order
from support_engine.progress import RunProgressCallback

logger = logging.getLogger(__name__)
ORDER_ID_PATTERN = re.compile(r"\bORD-\d{4,}\b", re.IGNORECASE)


def build_result(message: str, customer_id: str) -> dict:
    """Answer an order-status question from a matching mock order fixture."""
    match = ORDER_ID_PATTERN.search(message)
    if match is None:
        return {
            "outcome": "needs_order_id",
            "response": (
                "Please share your order number, such as ORD-1001, so I can check its status."
            ),
            "order": None,
        }

    order_id = match.group().upper()
    order = lookup_order(order_id, customer_id)
    if order is None:
        return {
            "outcome": "order_not_found",
            "response": (
                f"I could not find order {order_id} for this customer. "
                "Please check the order number."
            ),
            "order": None,
        }

    response = (
        f"Order {order['order_id']} is {order['status']} with {order['carrier']}. "
        f"Its estimated delivery date is {order['estimated_delivery']}."
    )
    return {"outcome": "order_status_found", "response": response, "order": order}


def process_run(run_id: str) -> None:
    """Claim one pending run, look up a mock order, and save the reply."""
    saved_id = UUID(run_id)
    engine = make_engine()
    try:
        with Session(engine) as session:
            with session.begin():
                event_id = session.scalar(
                    update(Run)
                    .where(Run.id == saved_id, Run.status == "pending")
                    .values(status="running")
                    .returning(Run.event_id)
                )
                if event_id is None:
                    if session.get(Run, saved_id) is None:
                        raise ValueError(f"Run {saved_id} does not exist")
                    logger.info("Skipping run %s: status is not pending", saved_id)
                    return
                session.add(RunEvent(run_id=saved_id, event_type="run.started"))
            publish_run_notice(str(saved_id))

            try:
                # Copy required input out of a short read transaction before mock service work.
                with session.begin():
                    saved_event = session.scalar(select(Event).where(Event.id == event_id))
                    if saved_event is None:
                        raise ValueError(f"Event for run {saved_id} does not exist")
                    payload = saved_event.payload
                    message = payload["message"]["text"]
                    customer_id = payload["customer_id"]

                state = make_agent(customer_id).invoke(
                    {"messages": [{"role": "user", "content": message}]},
                    config={
                        "callbacks": [
                            RunProgressCallback(
                                saved_id,
                                session_factory=lambda: Session(engine),
                                notice_publisher=publish_run_notice,
                            )
                        ]
                    },
                )
                response = state["messages"][-1].text
                result = {
                    "outcome": "agent_answered",
                    "response": response,
                    "order": None,
                }

                with session.begin():
                    session.execute(
                        update(Run)
                        .where(Run.id == saved_id)
                        .values(status="completed", result=result)
                    )
                    session.add(
                        RunEvent(
                            run_id=saved_id,
                            event_type="run.completed",
                            details=result,
                        )
                    )
                publish_run_notice(str(saved_id))
                logger.info("Completed run %s with outcome %s", saved_id, result["outcome"])
            except Exception as exc:
                with session.begin():
                    session.execute(update(Run).where(Run.id == saved_id).values(status="failed"))
                    session.add(
                        RunEvent(
                            run_id=saved_id,
                            event_type="run.failed",
                            details={"error_type": type(exc).__name__},
                        )
                    )
                publish_run_notice(str(saved_id))
                raise
    finally:
        engine.dispose()
