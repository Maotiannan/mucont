"""Private, process-local backup probes. No HTTP routes or operator sessions."""

import asyncio
import json
import os
import socket
import stat
import struct
from pathlib import Path

SOCKET = Path("/run/mucontract-backup/probe.sock")
FIELDS = {
    "file_service": {
        "maintenance",
        "maintenance_lock_id",
        "reason_code",
        "active_mutation_count",
    },
    "sync": {"state", "checked_at", "worker_active_jobs", "pending_nas_active_versions"},
    "worker_maintenance": {"observed_workers", "unpaused_workers", "active_mutations"},
}


def _peer_uid(sock):
    if hasattr(socket, "SO_PEERCRED"):
        return struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
    # macOS exposes LOCAL_PEERCRED as an xucred structure.
    if not hasattr(socket, "LOCAL_PEERCRED"):
        raise PermissionError("peer credentials unavailable")
    return struct.unpack_from("II", sock.getsockopt(0, socket.LOCAL_PEERCRED, 128))[1]


async def start_backup_channel(runtime, path=SOCKET):
    path.parent.mkdir(mode=0o700, exist_ok=True)
    directory = path.parent.lstat()
    if (
        not stat.S_ISDIR(directory.st_mode)
        or directory.st_uid != os.geteuid()
        or stat.S_IMODE(directory.st_mode) != 0o700
    ):
        raise PermissionError("unsafe backup socket directory")

    async def probe(reader, writer):
        try:
            if _peer_uid(writer.get_extra_info("socket")) != os.geteuid():
                return
            command = await asyncio.wait_for(reader.readuntil(b"\n"), 2)
            action = {b"status\n": runtime.status, b"recheck\n": runtime.recheck}.get(command)
            if action is None or not os.path.samestat(path.lstat(), bound):
                return
            result = await asyncio.to_thread(action)
            if os.path.samestat(path.lstat(), bound):
                writer.write(result.model_dump_json(include=FIELDS).encode())
                await writer.drain()
        except (
            OSError,
            ValueError,
            TimeoutError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
        ):
            pass
        finally:
            writer.close()

    server = await asyncio.start_unix_server(probe, path, limit=16, start_serving=False)
    path.chmod(0o600)
    bound = path.stat()
    await server.start_serving()
    return server


def request_probe(action, path=SOCKET):
    if action not in ("status", "recheck"):
        raise ValueError("unsupported backup action")
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(15)
        client.connect(str(path))
        if _peer_uid(client) != os.geteuid():
            raise PermissionError("invalid backup peer")
        client.sendall((action + "\n").encode())
        with client.makefile("rb") as response:
            result = json.loads(response.read(4096))
    if set(result) != set(FIELDS) or any(
        not isinstance(result[k], dict) or set(result[k]) != fields
        for k, fields in FIELDS.items()
        if k != "worker_maintenance" or result[k] is not None
    ):
        raise ValueError("invalid backup response")
    return result
