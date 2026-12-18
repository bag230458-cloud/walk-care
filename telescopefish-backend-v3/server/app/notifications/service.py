from __future__ import annotations

from typing import Any


def notify(
    conn: Any,
    user_id: int,
    kind: str,
    title: str,
    body: str,
    case_id: int | None = None,
) -> None:
    raise NotImplementedError("B07 notifications.notify is not implemented yet")
