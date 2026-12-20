from __future__ import annotations

from typing import Any

from fastapi.routing import APIRoute


def route_records(app: Any) -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    for route in app.routes:
        if isinstance(route, APIRoute):
            candidates = (route,)
        else:
            effective_route_contexts = getattr(route, "effective_route_contexts", None)
            if not callable(effective_route_contexts):
                continue
            candidates = effective_route_contexts()
        for candidate in candidates:
            original_route = getattr(candidate, "original_route", candidate)
            if not isinstance(original_route, APIRoute):
                continue
            endpoint = candidate.endpoint
            declared = getattr(endpoint, "__storage_access__", None)
            for method in sorted((candidate.methods or set()) - {"HEAD", "OPTIONS"}):
                if declared in {"read", "write", "file"}:
                    raise RuntimeError(
                        f"route {method} {candidate.path} uses retired storage access {declared}"
                    )
                records.append(
                    {
                        "method": method,
                        "path": candidate.path,
                        "access": declared
                        or ("database_read" if method == "GET" else "database_write"),
                        "endpoint": candidate.name,
                    }
                )
    return sorted(records, key=lambda item: (item["path"], item["method"]))
