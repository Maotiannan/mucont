from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import TypeVar, cast

from fastapi import Depends, Request

from mu_contract_api.core.dependencies import get_file_storage_runtime, request_storage_access
from mu_contract_api.modules.file_storage.runtime import FileStorageRuntime
from mu_contract_api.modules.platform.storage_runtime import StorageAccess


READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
Endpoint = TypeVar("Endpoint", bound=Callable[..., object])


def storage_access(access: StorageAccess) -> Callable[[Endpoint], Endpoint]:
    def decorate(endpoint: Endpoint) -> Endpoint:
        setattr(endpoint, "__storage_access__", access)
        return endpoint

    return decorate


def resolve_storage_access(request: Request) -> StorageAccess:
    return cast(StorageAccess, request_storage_access(request))


async def enforce_storage_access(
    request: Request,
    runtime: FileStorageRuntime = Depends(get_file_storage_runtime),
) -> AsyncIterator[None]:
    access = resolve_storage_access(request)
    if access in {"database_write", "file_write"}:
        with runtime.track_mutation(access):
            yield
        return
    runtime.assert_access(access)
    yield
