"""Route checks for plugin routers: which paths a plugin may claim.

Split out of :mod:`apps.plugins.host`, which re-exports every name here, so
callers keep importing them from the host. A plugin route is refused when it
overlaps a route the core, the store or an earlier plugin already serves, or
when one of the plugin's own earlier routes leaves it unreachable.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from starlette.routing import compile_path

from apps.plugins.installer import InstallError

if TYPE_CHECKING:
    from apps.plugins.host import PluginHost

_PARAM_RE = re.compile(r"\{[^}:]*(?::([^}]*))?\}")


def route_key(path: str) -> str:
    """A path as Starlette matches it: ``/x/{id}`` and ``/x/{name}`` are one route.

    The converter is kept (``str`` when none is named), so ``/x/{id:int}`` and
    ``/x/{slug:str}`` stay distinct: Starlette reaches each for its own segments.
    """
    return _PARAM_RE.sub(lambda m: "{:" + (m.group(1) or "str") + "}", path)


def _claim_routes(host: PluginHost, taken: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Refuse a route that overlaps one the core, the store or an earlier plugin serves; return the claims.

    The caller adds them to ``taken`` once the module passes every other check.

    Mount order differs (plugins go in before the store's router), so a
    conflict is either route matching every request of the other for one
    method: ``/plugins/{name}`` would swallow the store's ``/plugins/ui-slots``.
    """
    host.seal_routers()
    routes = [r for router in host.routers for r in router.routes]
    mine = [(method, "/api/v1" + getattr(r, "path", "")) for r in routes for method in _methods(r)]
    for method, path in mine:
        for other_method, other in taken:
            if _same_method(method, other_method) and (_shadows(other, path) or _shadows(path, other)):
                raise InstallError(
                    "conflict", f"{method} {path} overlaps {other}, already served by the core or another plugin"
                )
    _check_own_routes(routes)
    return mine


def _methods(route: Any) -> list[str]:
    """A route's HTTP methods; ``*`` for one that takes any (a websocket or a mount)."""
    return sorted(getattr(route, "methods", None) or {"*"})


def _same_method(a: str, b: str) -> bool:
    return a == b or "*" in (a, b)


def taken_routes(routes: Iterable[Any], prefix: str = "") -> list[tuple[str, str]]:
    """``(method, path)`` for each route already in the app, as ``load_enabled`` takes them.

    A mount (static files, a sub-app) answers everything under its path.
    """
    out: list[tuple[str, str]] = []
    for route in routes:
        path = prefix + getattr(route, "path", "")
        if not hasattr(route, "methods") and hasattr(route, "routes"):
            path = path.rstrip("/") + "/{rest:path}"
        out.extend((method, path) for method in _methods(route))
    return out


def _check_own_routes(routes: list[Any]) -> None:
    """Refuse a plugin route that one of its earlier routes leaves unreachable.

    Starlette sends a request to the first route that matches, so ``GET
    /x/{name}`` before ``GET /x/special`` (or ``{v:str}`` before ``{v:int}``)
    loads with the second never called. The reverse orders are fine, as is one
    path with different methods.
    """
    earlier: dict[str, list[str]] = {}
    for route in routes:
        path = "/api/v1" + getattr(route, "path", "")
        for method in _methods(route):
            for before in earlier.get(method, []):
                if _shadows(before, path):
                    raise InstallError(
                        "conflict", f"{method} {path} is unreachable: this plugin's earlier route {before} matches it"
                    )
            earlier.setdefault(method, []).append(path)


#: Values each converter matches, standing in for "every request" of a route
#: template: a route shadows a later one when its compiled matcher accepts all of
#: them. ``str`` mixes letters, digits and a dot so ``{n:int}`` or ``{x}.json``
#: before ``{name}`` is not read as covering it.
_CONVERTER_SAMPLES: dict[str, tuple[str, ...]] = {
    "str": ("a", "x-1.b", "123"),
    "path": ("a", "a/b.c"),
    "int": ("0", "42"),
    "float": ("1.5", "2"),
    "uuid": ("123e4567-e89b-12d3-a456-426614174000",),
}
#: Beyond this many combinations, sample each parameter on its own instead.
_MAX_SAMPLES = 256
_TEMPLATE_PARAM = re.compile(r"\{[^}:]*(?::([^}]*))?\}")


def _request_samples(path: str) -> list[str] | None:
    """Concrete paths ``path`` matches, one per combination of converter samples.

    None when it uses a converter without samples; the caller then compares templates.
    """
    parts = _TEMPLATE_PARAM.split(path)  # literal, converter, literal, converter, ...
    choices: list[tuple[str, ...]] = []
    for i, part in enumerate(parts):
        if i % 2 == 0:
            choices.append((part,))
            continue
        samples = _CONVERTER_SAMPLES.get(part or "str")
        if samples is None:
            return None
        choices.append(samples)
    combos = 1
    for options in choices:
        combos *= len(options)
    if combos <= _MAX_SAMPLES:
        return ["".join(combo) for combo in itertools.product(*choices)]
    # Too many to try all: the first sample everywhere, then each parameter varied
    # alone, so every parameter's every sample is tried (a prefix of the product
    # would only ever vary the last parameters).
    base = [options[0] for options in choices]
    return ["".join(base)] + [
        "".join([*base[:i], option, *base[i + 1 :]]) for i, options in enumerate(choices) for option in options[1:]
    ]


def _shadows(first: str, later: str) -> bool:
    """Whether route ``first`` matches every request route ``later`` would.

    ``first`` is compiled by Starlette itself, so mixed segments such as
    ``{stem}.json`` and every converter it knows match exactly as they will
    at runtime.
    """
    samples = _request_samples(later)
    try:
        matcher = compile_path(first)[0]
    except (AssertionError, KeyError, ValueError):
        matcher = None
    if samples is None or matcher is None:
        return route_key(first) == route_key(later)
    return all(matcher.match(sample) is not None for sample in samples)
