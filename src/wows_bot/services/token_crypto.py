"""AES-256-GCM envelope encryption for stored Wargaming tokens and private snapshots."""

from __future__ import annotations

import base64
import json
import os
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class TokenCryptoError(RuntimeError):
    """Raised when WG_TOKEN_KEYS configuration is missing or malformed."""


class TokenUndecryptableError(RuntimeError):
    """Raised when ciphertext cannot be decrypted (unknown kid or AES-GCM tag mismatch)."""


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64url_decode(raw: str) -> bytes:
    s = raw.strip()
    if not s:
        raise ValueError("empty base64url string")
    pad = "=" * ((4 - len(s) % 4) % 4)
    return base64.urlsafe_b64decode(s + pad)


def generate_token_key() -> str:
    """Generate a fresh 32-byte base64url key suitable for WG_TOKEN_KEYS."""
    return _b64url_encode(os.urandom(32))


class TokenCipher:
    """Multi-key AES-256-GCM cipher with explicit AAD binding and key rotation support.

    Format of `WG_TOKEN_KEYS`: comma-separated `<kid>:<base64url-32-bytes>` pairs,
    e.g. `"prod-k2:<b64>,prod-k1:<b64>"`. The first key encrypts; all listed keys can decrypt.
    """

    def __init__(self, keys: list[tuple[str, bytes]]) -> None:
        if not keys:
            raise TokenCryptoError("WG_TOKEN_KEYS must define at least one 32-byte key")
        seen: set[str] = set()
        self._aead: dict[str, AESGCM] = {}
        self._primary_kid = keys[0][0]
        for kid, raw in keys:
            if not kid or ":" in kid or "," in kid or len(kid) > 64:
                raise TokenCryptoError(f"Invalid key id in WG_TOKEN_KEYS: {kid!r}")
            if kid in seen:
                raise TokenCryptoError(f"Duplicate key id in WG_TOKEN_KEYS: {kid!r}")
            if len(raw) != 32:
                raise TokenCryptoError(f"Key {kid!r} must decode to exactly 32 bytes (got {len(raw)})")
            seen.add(kid)
            self._aead[kid] = AESGCM(raw)

    @classmethod
    def from_env_string(cls, raw_spec: str) -> TokenCipher:
        spec = (raw_spec or "").strip()
        if not spec:
            raise TokenCryptoError("WG_TOKEN_KEYS is empty")
        parsed: list[tuple[str, bytes]] = []
        for entry in spec.split(","):
            part = entry.strip()
            if not part:
                continue
            if ":" not in part:
                raise TokenCryptoError("Each WG_TOKEN_KEYS entry must be '<kid>:<base64url-key>'")
            kid, b64_key = part.split(":", 1)
            kid = kid.strip()
            try:
                key_bytes = _b64url_decode(b64_key)
            except Exception as exc:
                raise TokenCryptoError(f"Key {kid!r} is not valid base64url") from exc
            parsed.append((kid, key_bytes))
        return cls(parsed)

    @property
    def primary_kid(self) -> str:
        return self._primary_kid

    @property
    def key_ids(self) -> tuple[str, ...]:
        return tuple(self._aead.keys())

    def has_kid(self, kid: str) -> bool:
        return kid in self._aead

    def encrypt_str(self, plaintext: str, *, aad: str) -> tuple[str, str]:
        nonce = os.urandom(12)
        ct = self._aead[self._primary_kid].encrypt(
            nonce,
            plaintext.encode("utf-8"),
            aad.encode("utf-8"),
        )
        return self._primary_kid, _b64url_encode(nonce + ct)

    def decrypt_str(self, kid: str, ciphertext: str, *, aad: str) -> str:
        aead = self._aead.get(kid)
        if aead is None:
            raise TokenUndecryptableError(f"unknown_kid:{kid}")
        try:
            raw = _b64url_decode(ciphertext)
            if len(raw) < 12 + 16:
                raise TokenUndecryptableError("ciphertext_too_short")
            nonce, body = raw[:12], raw[12:]
            pt = aead.decrypt(nonce, body, aad.encode("utf-8"))
            return pt.decode("utf-8")
        except TokenUndecryptableError:
            raise
        except (InvalidTag, ValueError, UnicodeDecodeError) as exc:
            raise TokenUndecryptableError("decryption_failed") from exc

    def encrypt_json(self, payload: dict[str, Any], *, aad: str) -> tuple[str, str]:
        serialized = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        return self.encrypt_str(serialized, aad=aad)

    def decrypt_json(self, kid: str, ciphertext: str, *, aad: str) -> dict[str, Any]:
        text = self.decrypt_str(kid, ciphertext, aad=aad)
        try:
            obj = json.loads(text)
        except ValueError as exc:
            raise TokenUndecryptableError("invalid_decrypted_json") from exc
        if not isinstance(obj, dict):
            raise TokenUndecryptableError("invalid_decrypted_json_type")
        return obj


def token_aad(row_id: str, realm: str, wg_account_id: int) -> str:
    return f"wgtok|v1|{row_id}|{realm}|{int(wg_account_id)}"


def snapshot_aad(authorization_id: str, realm: str, wg_account_id: int) -> str:
    return f"wgsnap|v1|{authorization_id}|{realm}|{int(wg_account_id)}"
