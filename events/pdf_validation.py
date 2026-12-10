"""Shared, server-authoritative PDF upload validation."""

from __future__ import annotations

import io
import re
import subprocess
import sys
from pathlib import PurePosixPath

from django.core.exceptions import ValidationError
from pypdf import PdfReader

PDF_MIME = "application/pdf"
PDF_MAX_BYTES = 100 * 1024 * 1024
PDF_MAX_PAGES = 500
PDF_MAX_OBJECTS = 10_000
PDF_PARSE_TIMEOUT_SECONDS = 3
PDF_PARSE_MEMORY_BYTES = 256 * 1024 * 1024
_OBJECT_RE = re.compile(rb"(?m)^\s*\d+\s+\d+\s+obj\b")


def _set_worker_memory_limit():
    """Apply a best-effort hard address-space limit on POSIX workers."""
    try:
        import resource
        current = resource.getrlimit(resource.RLIMIT_AS)[0]
        requested = PDF_PARSE_MEMORY_BYTES if current == resource.RLIM_INFINITY else min(current, PDF_PARSE_MEMORY_BYTES)
        resource.setrlimit(resource.RLIMIT_AS, (requested, requested))
    except (ImportError, OSError, ValueError):
        # Windows has no compatible stdlib address-space limit. Other limits
        # still apply on every supported host.
        return


def _parse_pdf_bytes(payload):
    _set_worker_memory_limit()
    try:
        reader = PdfReader(io.BytesIO(payload), strict=True)
        if reader.is_encrypted:
            raise ValueError("encrypted PDF is unsupported")
        page_count = len(reader.pages)
        if not 0 < page_count <= PDF_MAX_PAGES:
            raise ValueError("page limit exceeded")
        return True
    except Exception:  # parser errors must become controlled validation
        return False


def _read_upload(uploaded_file, max_bytes):
    try:
        uploaded_file.seek(0)
        chunks = []
        total = 0
        for chunk in uploaded_file.chunks():
            total += len(chunk)
            if total > max_bytes:
                raise ValueError("size limit exceeded")
            chunks.append(chunk)
        payload = b"".join(chunks)
        uploaded_file.seek(0)
        return payload
    except (AttributeError, OSError, ValueError) as exc:
        try:
            uploaded_file.seek(0)
        except (AttributeError, OSError):
            pass
        raise ValidationError({"file": "The PDF could not be read within the safe limits."}) from exc


def validate_pdf_upload(uploaded_file, *, max_bytes=PDF_MAX_BYTES, field="file", label="PDF document"):
    """Validate MIME, framing and parsed PDF structure before storage writes."""
    if uploaded_file is None:
        raise ValidationError({field: f"A {label} is required."})
    if str(getattr(uploaded_file, "content_type", "") or "").lower() != PDF_MIME:
        raise ValidationError({field: f"Only valid {label}s are supported."})
    if getattr(uploaded_file, "size", 0) > max_bytes:
        raise ValidationError({field: f"The {label} exceeds the configured size limit."})
    payload = _read_upload(uploaded_file, max_bytes)
    if not payload.startswith(b"%PDF-") or b"%%EOF" not in payload[-4096:]:
        raise ValidationError({field: f"Only valid {label}s are supported."})
    if len(_OBJECT_RE.findall(payload)) > PDF_MAX_OBJECTS:
        raise ValidationError({field: f"The {label} contains too many PDF objects."})

    worker = (
        "import sys; from events.pdf_validation import _parse_pdf_bytes; "
        "sys.exit(0 if _parse_pdf_bytes(sys.stdin.buffer.read()) else 1)"
    )
    try:
        completed = subprocess.run(
            [sys.executable, "-c", worker], input=payload, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=PDF_PARSE_TIMEOUT_SECONDS, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValidationError({field: f"The {label} could not be parsed within safe resource limits."}) from exc
    if completed.returncode != 0:
        raise ValidationError({field: f"Only valid, unencrypted {label}s are supported."})
    uploaded_file.seek(0)
    return uploaded_file


def safe_pdf_filename(uploaded_file, fallback="document.pdf"):
    filename = PurePosixPath(str(getattr(uploaded_file, "name", fallback)).replace("\\", "/")).name
    return (filename if filename not in {"", ".", ".."} else fallback)[:255]
