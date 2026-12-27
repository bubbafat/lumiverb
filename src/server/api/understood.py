"""What a request says and this server doesn't know is refused, never ignored
(ADR-026 decision 6): 400 not_understood, details.kind and details.name saying
what.

An app can be newer than its server. Ignoring what only the newer one knows
gives an answer that looks right and isn't: a filter left out finds the whole
library, a field left out says "saved" when part of it wasn't, a
`?dry_run=true` left out does the thing. So:

- a field in a JSON body, at any depth: every model a body is read as is a
  RequestModel (models/request_model.py; tests/test_understood.py holds every route to it), and its
  refusal becomes not_understood in errors.py;
- a query parameter: `gate`, the last of the app's own dependencies (main.py): after sign-in, before a route's own role;
- a filter, or a value a filter can't read: models/filter_registry.py;
- a sort or its direction: routers/query.py.

What a body holds free-form is judged by what reads it: how a thing was made
(LineageIn), a plug-in's settings and outputs, a location guess's reasons.

Not checked: a header, a multipart form's fields, what's sent to a retired
route (410 gone, naming what replaced it), and a scanning computer's check-in,
which is where the two sides settle which protocol they speak.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from fastapi import Request

from src.server.api.errors import not_understood

# A public page's requests all say which library or project they're for: the middleware reads it (middleware.py),
# whether or not the route does.
ON_ANY_ROUTE = frozenset({"public_library_id", "public_project_id"})


async def gate(request: Request) -> None:
    """Before a route runs: a query parameter it doesn't take is a 400."""
    names = set(request.query_params) - ON_ANY_ROUTE
    if not names:
        return
    route = request.scope.get("route")
    dependant = getattr(route, "dependant", None)
    if dependant is None or getattr(route.endpoint, "retired", False):  # type: ignore[union-attr]
        return
    if unknown := sorted(names - set(_takes(dependant))):
        raise not_understood("parameter", unknown[0])


def _takes(dependant: Any) -> Iterator[str]:
    """Every query parameter a route takes, its dependencies' too."""
    for field in dependant.query_params:
        yield field.alias
    for inner in dependant.dependencies:
        yield from _takes(inner)
