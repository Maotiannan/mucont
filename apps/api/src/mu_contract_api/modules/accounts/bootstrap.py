"""Deployment-only offline verification. Never creates a session or runtime permissions."""

import base64
import hashlib
import json
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from hmac import compare_digest
from pathlib import Path
from uuid import UUID


@dataclass(frozen=True)
class BootstrapAdmin:
    userId: str
    level: int
    parentId: str | None
    directoryRevision: str
    nonce: str
    expires: int


def decode(text):
    if not isinstance(text, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", text):
        raise ValueError("bad_encoding")
    raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    if base64.urlsafe_b64encode(raw).rstrip(b"=").decode() != text:
        raise ValueError("bad_encoding")
    return raw


def verified_pair(manifest, public_key, fingerprint):
    if (
        len(manifest) > 16384
        or len(public_key) > 1024
        or not compare_digest(hashlib.sha256(public_key).hexdigest(), fingerprint)
    ):
        raise ValueError("untrusted_key")
    # DER SubjectPublicKeyInfo for Ed25519 (RFC 8410), followed by a 32-byte key.
    if not public_key.startswith(b"-----BEGIN PUBLIC KEY-----"):
        raise ValueError("bad_public_key")
    der = base64.b64decode(b"".join(public_key.splitlines()[1:-1]), validate=True)
    if len(der) != 44 or not der.startswith(bytes.fromhex("302a300506032b6570032100")):
        raise ValueError("wrong_algorithm")
    envelope = json.loads(manifest)
    if set(envelope) != {"payload", "signature"}:
        raise ValueError("bad_envelope")
    payload = envelope["payload"]
    content = decode(payload)
    signature = decode(envelope["signature"])
    if len(signature) != 64:
        raise ValueError("signature_size")
    with tempfile.TemporaryDirectory(prefix="staff-verify-") as tmp:
        for key, value in (
            ("key.der", der),
            ("message", payload.encode("ascii")),
            ("signature", signature),
        ):
            (Path(tmp) / key).write_bytes(value)
        result = subprocess.run(
            [
                "openssl",
                "pkeyutl",
                "-verify",
                "-pubin",
                "-keyform",
                "DER",
                "-inkey",
                "key.der",
                "-rawin",
                "-in",
                "message",
                "-sigfile",
                "signature",
            ],
            cwd=tmp,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        if result.returncode:
            raise ValueError("signature_invalid")
    data = json.loads(content.decode("utf-8"))
    if data["purpose"] != "muledger-cont-bootstrap-v1" or data["aud"] != "mucont":
        raise ValueError("wrong_purpose")
    iat, exp = data["iat"], data["exp"]
    if type(iat) is not int or type(exp) is not int or not iat <= time.time() < exp <= iat + 900:
        raise ValueError("expired_manifest")
    nonce = str(UUID(data["nonce"]))
    users = data["users"]
    if not isinstance(users, list) or len(users) != 2:
        raise ValueError("expected_pair")
    root, owner = sorted(users, key=lambda user: user["level"])
    if (
        root["userId"] == owner["userId"]
        or root["parentId"] is not None
        or owner["parentId"] != root["userId"]
    ):
        raise ValueError("invalid_tree")
    revision = hashlib.sha256(manifest).hexdigest()
    result = []
    for level, user in enumerate((root, owner), 1):
        if (
            type(user["level"]) is not int
            or user["level"] != level
            or user["role"] != "ADMIN"
            or user["contAccess"] is not True
            or not isinstance(user["userId"], str)
            or not 1 <= len(user["userId"].strip()) <= 64
        ):
            raise ValueError("invalid_admin")
        result.append(BootstrapAdmin(user["userId"], level, user["parentId"], revision, nonce, exp))
    return tuple(result)
