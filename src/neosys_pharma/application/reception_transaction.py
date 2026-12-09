"""Minimal P7 transaction adapter over P3's single commit owner."""
from collections.abc import Callable
from typing import Any
from uuid import UUID


def execute_reception_operation(
    stock_service,
    *,
    key: UUID,
    payload: dict[str, Any],
    action: Callable[[], Any],
    authorize: Callable[[], None],
    kind: str = "P7:RECEPTION_CONFIRMEE",
) -> Any:
    """Authorize before idempotency replay, then delegate ownership to P3.

    ``authorize`` is expected to validate the current actor, tenant, site, and
    action-level permission. It deliberately runs before ``operation`` because
    P3 can return a stored result without invoking ``action`` on a replay.
    This adapter opens no session and performs no commit of its own.
    """
    authorize()
    return stock_service.operation(
        key,
        kind,
        payload,
        action,
    )
