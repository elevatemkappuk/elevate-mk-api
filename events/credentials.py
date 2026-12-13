"""Phase 3D encrypted ticket credential primitives.

Keys are supplied by secure deployment configuration. This module never
generates, prints, persists or logs encryption keys.
"""

import base64
import hashlib
import json
import secrets
from dataclasses import dataclass
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings


class CredentialInfrastructureUnavailable(RuntimeError):
    """Raised when configured ticket encryption cannot be used safely."""


@dataclass(frozen=True)
class IssuedTicketCredential:
    credential: str
    credential_digest: str
    credential_ciphertext: bytes
    credential_nonce: bytes
    credential_key_version: str


def _decode_key(value):
    if not isinstance(value, str) or not value:
        raise CredentialInfrastructureUnavailable("Ticket encryption key is unavailable.")
    try:
        decoded = base64.b64decode(value.encode("ascii"), altchars=b"-_", validate=True)
    except (ValueError, TypeError, UnicodeError) as exc:
        raise CredentialInfrastructureUnavailable("Ticket encryption key is malformed.") from exc
    if len(decoded) != 32:
        raise CredentialInfrastructureUnavailable("Ticket encryption key must be 256-bit.")
    return decoded


def _configured_keys():
    active_version = getattr(settings, "EVENTS_TICKET_ACTIVE_KEY_VERSION", "")
    active_value = getattr(settings, "EVENTS_TICKET_ACTIVE_KEY", "")
    if not active_version or not active_value:
        raise CredentialInfrastructureUnavailable("Active ticket encryption key is unavailable.")
    keys = {active_version: _decode_key(active_value)}
    previous = getattr(settings, "EVENTS_TICKET_PREVIOUS_KEYS", "{}") or "{}"
    try:
        previous = json.loads(previous) if isinstance(previous, str) else previous
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise CredentialInfrastructureUnavailable("Previous ticket encryption keys are malformed.") from exc
    if not isinstance(previous, dict):
        raise CredentialInfrastructureUnavailable("Previous ticket encryption keys are malformed.")
    for version, value in previous.items():
        if not isinstance(version, str) or not version or version == active_version:
            raise CredentialInfrastructureUnavailable("Ticket encryption key versions are malformed.")
        keys[version] = _decode_key(value)
    return active_version, keys


def _aad(ticket_public_id):
    try:
        ticket_id = UUID(str(ticket_public_id))
    except (TypeError, ValueError, AttributeError) as exc:
        raise CredentialInfrastructureUnavailable("Ticket identity is malformed.") from exc
    return b"elevate-mk:ticket-credential:v1:" + str(ticket_id).encode("ascii")


class SecureTicketCredentialService:
    """Issue and decrypt opaque credentials using AES-GCM and key versions."""

    def issue(self, *, participation, ticket_public_id):
        active_version, keys = _configured_keys()
        raw = secrets.token_bytes(32)
        credential = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        nonce = secrets.token_bytes(12)
        ciphertext = AESGCM(keys[active_version]).encrypt(nonce, raw, _aad(ticket_public_id))
        return IssuedTicketCredential(
            credential=credential,
            credential_digest=hashlib.sha256(raw).hexdigest(),
            credential_ciphertext=ciphertext,
            credential_nonce=nonce,
            credential_key_version=active_version,
        )

    def decrypt(self, *, ticket, credential=None):
        _active_version, keys = _configured_keys()
        key = keys.get(ticket.credential_key_version)
        if key is None or not ticket.credential_ciphertext or not ticket.credential_nonce:
            raise CredentialInfrastructureUnavailable("Ticket encryption key is unavailable.")
        try:
            raw = AESGCM(key).decrypt(ticket.credential_nonce, bytes(ticket.credential_ciphertext), _aad(ticket.public_id))
        except (InvalidTag, ValueError, TypeError) as exc:
            raise CredentialInfrastructureUnavailable("Ticket credential cannot be authenticated.") from exc
        if hashlib.sha256(raw).hexdigest() != ticket.credential_digest:
            raise CredentialInfrastructureUnavailable("Ticket credential integrity check failed.")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def credential_digest(credential):
    if not isinstance(credential, str) or not credential:
        raise CredentialInfrastructureUnavailable("Ticket credential is malformed.")
    try:
        padding = "=" * (-len(credential) % 4)
        raw = base64.b64decode((credential + padding).encode("ascii"), altchars=b"-_", validate=True)
    except (ValueError, TypeError, UnicodeError) as exc:
        raise CredentialInfrastructureUnavailable("Ticket credential is malformed.") from exc
    if len(raw) != 32:
        raise CredentialInfrastructureUnavailable("Ticket credential is malformed.")
    return hashlib.sha256(raw).hexdigest()
