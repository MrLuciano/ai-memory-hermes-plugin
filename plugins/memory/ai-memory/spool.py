"""Durable local spool for hook events that could not be delivered.

ai-memory answers ``POST /hook`` with **202 before it persists**: the event is
queued and stored asynchronously. A crash between the 202 and the write loses
it, and so does a server that is down when the event is sent.

Upstream's own hook client keeps an undeliverable event on disk and replays it
later (``ai-memory recover``). This module is the same idea for the Hermes
provider, which had no equivalent: ``send_hook`` swallowed every failure and
the event was gone.

The spool is deliberately local to the plugin rather than delegating to
``ai-memory hook --event ...`` on stdin:

- it does not require the ai-memory CLI to be installed alongside Hermes;
- it does not depend on the CLI's authentication, which is read from
  ``auth.json`` at drain time and may not exist for a token-based install;
- the plugin already has the event, the target scope and the bearer token.

The drain uses ``POST /hook/batch``, which upstream added for exactly this:
it processes the events inline and answers with a per-item outcome, so a
drain can tell a delivered event from one the server discarded.

Format: one JSON file per event, named ``<created_ms>-<pid><seq>.json`` (hex
after the dash) and readable by its owner only (0600, in a 0700 directory), holding
the full request URL (with its query) and the raw body — the same ``{url,
body}`` pair the batch endpoint takes. The bearer token is NOT stored: it is
resolved from the live config when the spool is drained, so a rotated token is
picked up and a spool file never holds a credential.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

log = logging.getLogger("ai-memory")

# Upstream caps one batch at 256 items (MAX_HOOK_BATCH_ITEMS) and the body at
# 10 MiB. Stay under both, and under a fraction of the byte budget so one
# large event cannot starve the rest.
MAX_BATCH_ITEMS = 64
MAX_BATCH_BYTES = 512 * 1024

# How long a spooled event is kept before it is given up on. Upstream uses a
# similar TTL for its own spool; a week is long enough to cover an outage and
# short enough that a permanently undeliverable event does not linger.
MAX_EVENT_AGE_MS = 7 * 24 * 60 * 60 * 1000

# Attempts before an event is dropped. Upstream charges an attempt only when
# a delivery reached a server and missed it, never for an endpoint-level
# outage, so a server that is down for a week does not burn the budget.
MAX_ATTEMPTS = 5

_SEQ = 0
_SEQ_LOCK = threading.Lock()
# The sequence is written in HEX (``%016x``), so the pattern must accept hex
# digits, not only decimal ones.
_FILENAME_RE = re.compile(r"^(\d+)-([0-9a-fA-F]+)\.json$")


def spool_dir(hermes_home: str) -> Path:
    """The spool directory for a Hermes profile."""
    return Path(hermes_home) / ".ai-memory-hook-spool"


def _ensure_private_dir(spool: Path) -> None:
    """Create the spool directory readable by its owner only.

    A spooled event holds the user's prompt text and working directory, so
    neither the directory nor its files may be readable by other users on a
    shared host. An existing directory is tightened too; on a filesystem that
    ignores POSIX modes (Windows) the ``chmod`` is a harmless no-op.
    """
    spool.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(spool, 0o700)
    except OSError:
        log.debug("ai-memory: could not restrict the spool directory %s", spool)


def _write_private(target: Path, payload: dict[str, Any]) -> None:
    """Atomically write *payload* to *target* with mode 0600.

    The temporary file has a unique name and is created exclusively, so two
    writers never share it, and it is renamed into place, so a crash cannot
    leave a half-written event that would fail to parse on the next drain.
    """
    tmp = target.with_name(f"{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _next_name(created_ms: int) -> str:
    """A spool file name no other writer can produce.

    The sequence is taken under a lock, so two threads cannot draw the same
    number, and carries the process id, so two processes sharing a profile
    cannot either. It is written in hex, as ``_FILENAME_RE`` expects.
    """
    global _SEQ
    with _SEQ_LOCK:
        _SEQ += 1
        seq = _SEQ
    return f"{created_ms}-{os.getpid():08x}{seq:016x}.json"


def enqueue(spool: Path, url: str, body: dict[str, Any]) -> bool:
    """Record one undeliverable event. Returns True when it was written."""
    try:
        _ensure_private_dir(spool)
    except OSError:
        log.warning("ai-memory: cannot create the hook spool at %s", spool, exc_info=True)
        return False

    created_ms = int(time.time() * 1000)
    target = spool / _next_name(created_ms)
    payload = {
        "url": url,
        "body": body,
        "created_ms": created_ms,
        "attempts": 0,
    }
    try:
        _write_private(target, payload)
    except OSError:
        log.warning("ai-memory: cannot spool the hook event", exc_info=True)
        return False
    return True


def _read_entry(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if not isinstance(data.get("url"), str) or "body" not in data:
        return None
    return data


def pending(spool: Path) -> list[Path]:
    """Spooled event files, oldest first.

    Unparseable files are ignored rather than raising: one corrupt entry must
    not stop the rest of the spool from draining.
    """
    if not spool.is_dir():
        return []
    found: list[tuple[int, str, Path]] = []
    try:
        entries = list(spool.iterdir())
    except OSError:
        return []
    for path in entries:
        if not path.is_file():
            continue
        match = _FILENAME_RE.match(path.name)
        if not match:
            continue
        found.append((int(match.group(1)), path.name, path))
    found.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in found]


def build_batch(spool: Path) -> tuple[list[dict[str, Any]], list[Path]]:
    """Read the spool into a batch and the files that back it.

    The batch honours the item and byte caps, and skips events that are too
    old or have exhausted their attempts. The returned paths are the files
    the batch was built from: only those may be deleted once the server has
    acknowledged them.
    """
    items: list[dict[str, Any]] = []
    used: list[Path] = []
    size = 0
    now_ms = int(time.time() * 1000)
    for path in pending(spool):
        entry = _read_entry(path)
        if entry is None:
            # Unparseable: drop it rather than retrying it forever.
            try:
                path.unlink()
            except OSError:
                pass
            continue
        created = int(entry.get("created_ms") or 0)
        attempts = int(entry.get("attempts") or 0)
        if now_ms - created > MAX_EVENT_AGE_MS or attempts >= MAX_ATTEMPTS:
            try:
                path.unlink()
            except OSError:
                pass
            continue
        body = entry.get("body")
        if not isinstance(body, dict):
            body = {}
        encoded = len(json.dumps(body))
        if items and (len(items) >= MAX_BATCH_ITEMS or size + encoded > MAX_BATCH_BYTES):
            break
        items.append({"url": str(entry["url"]), "body": body})
        used.append(path)
        size += encoded
    return items, used


def acknowledge(paths: list[Path]) -> None:
    """Delete the spool files the server acknowledged."""
    for path in paths:
        try:
            path.unlink()
        except OSError:
            log.debug("ai-memory: could not remove the spooled event %s", path)


def count_attempt(paths: list[Path]) -> None:
    """Charge one delivery attempt to each of the given spool files.

    Only a delivery that reached a server and missed counts. A transport
    failure never reaches this function, so an outage does not consume the
    attempt budget.
    """
    for path in paths:
        # A file that is gone was acknowledged or expired meanwhile: never
        # write it back. (``_read_entry`` returns ``None`` for it.)
        entry = _read_entry(path)
        if entry is None:
            continue
        entry["attempts"] = int(entry.get("attempts") or 0) + 1
        try:
            _write_private(path, entry)
        except OSError:
            log.debug("ai-memory: could not update the spooled event %s", path)


def spool_health(spool: Path) -> dict[str, Any]:
    """A small summary of the spool, for diagnostics."""
    files = pending(spool)
    return {
        "pending": len(files),
        "directory": str(spool),
        "exists": spool.is_dir(),
    }
