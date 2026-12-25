# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""A brief, a check or a catch-up made where the corpus already is.

The background process sent every approved line over its socket and the command then
rendered 6,000 characters of them: at 25,000 lines that took longer than doing all of it
without the process. These make the result there and send only that. The same
functions run in both places, so what comes back is what the command would have made
itself.
"""

from __future__ import annotations

from dataclasses import fields
from typing import Any

#: The operations the background process answers beside the public memory ones.
OPERATIONS = ("brief", "check", "catch_up")


async def render(operation: str, request: dict[str, Any], options: dict[str, Any]) -> dict:
    """The result asked for, as plain data."""
    from asyncio import to_thread

    from verilore.api.models.memory import MemoryRequest
    from verilore.api.services.memory_public import execute

    current = await execute("current", MemoryRequest.model_validate(request))

    def make() -> dict:
        if operation == "brief":
            from verilore.brief import render_brief

            return _plain(render_brief(current, path_prefix=request.get("path_prefix"), **options))
        if operation == "catch_up":
            from verilore.catch_up import catch_up

            return _plain(catch_up(current, path_prefix=request.get("path_prefix"), **options))
        from verilore.check import check_draft

        return _plain(check_draft(current=current, **options))

    return await to_thread(make)


def _plain(result: Any) -> dict[str, Any]:
    """A result's fields, with the objects inside them as their own fields."""
    out = {}
    for field in fields(result):
        value = getattr(result, field.name)
        if isinstance(value, tuple):
            value = [
                _plain(item) if hasattr(item, "__dataclass_fields__") else item for item in value
            ]
        out[field.name] = value
    return out


def restore(operation: str, data: dict[str, Any]) -> Any:
    """The `Brief`, `Check` or `CatchUp` that `render` made."""
    from verilore.brief import Brief
    from verilore.catch_up import CatchUp
    from verilore.check import Check, Finding
    from verilore.review import Pair

    inner = {"possible_conflicts": Pair, "disagreements": Pair, "findings": Finding}

    def whole(name: str, value: Any) -> Any:
        if not isinstance(value, list):
            return value
        if name in inner:
            made = [
                {key: tuple(part) if isinstance(part, list) else part for key, part in item.items()}
                for item in value
            ]
            return tuple(inner[name](**item) for item in made)
        return tuple(value)

    kind = {"brief": Brief, "check": Check, "catch_up": CatchUp}[operation]
    return kind(**{name: whole(name, value) for name, value in data.items()})
