from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

# See __init__.py: relative import when loaded as a package, absolute sibling
# names when loaded standalone. Neither path puts the plugin directory on
# sys.path, so these modules cannot shadow a host module of the same name.
try:
    from . import spool as hook_spool
    from .config import AiMemoryConfig, marker_briefing, marker_routing
except ImportError:  # pragma: no cover - exercised by the standalone path
    import spool as hook_spool  # type: ignore[no-redef]
    from config import (  # type: ignore[no-redef]
        AiMemoryConfig,
        marker_briefing,
        marker_routing,
    )

log = logging.getLogger("ai-memory")

# Hermes abandons an external provider prefetch after 8s
# (agent/memory_manager.py:42 and :388-395), keeping the call running in the
# background but discarding its result. A search that outlives that window is
# therefore wasted, so stay comfortably under the host bound. Session end does
# not share this budget; it keeps the longer SESSION_END_TIMEOUT below.
SEARCH_TIMEOUT = 5.0
HOOK_TIMEOUT = 0.5
# A batch drain is a background delivery, not a turn-critical call.
DRAIN_TIMEOUT = 10.0
WRITE_TIMEOUT = 10.0
# Read-back budget for a write: the pre-write read that preserves a pin and
# the post-timeout read that tells a landed write from a lost one. Same
# loopback server as the write, so a slow read is a failure signal, not a
# reason to hold the turn.
READ_TIMEOUT = 2.0
# Handoff is fetched once, synchronously, on session start against a
# loopback server. Keep it short so a stalled server cannot delay startup.
HANDOFF_TIMEOUT = 2.0
# Session end carries no transcript (ai-memory stores only the lifecycle row),
# so it gets the write budget instead of the 0.5s turn-hook budget.
SESSION_END_TIMEOUT = 10.0
# The pre-compact checkpoint carries only the session id, and ai-memory answers
# POST /hook with 202 before it processes anything
# (crates/ai-memory-hooks/src/router.rs:3 and :1153-1165), so the round trip is
# the acknowledgement alone. HOOK_TIMEOUT's 0.5s is tuned for events that fire
# every turn; a compaction is rare and its checkpoint is the only one a long
# session gets before the context is rewritten, so it gets a wider margin. It
# stays well inside the provider's 5s generic shutdown join slice, and a
# delivery that still fails is spooled like any other hook event.
PRE_COMPACT_TIMEOUT = 2.0
# A local server that is down fails every call immediately; after this many
# consecutive transport failures the client pauses instead of paying a timeout
# on every turn. ``last_failure()`` explains the pause.
FAILURE_THRESHOLD = 3
COOLDOWN_SECONDS = 60.0


_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:/")
_PINNED_LINE_RE = re.compile(
    r"^\s*pinned\s*:\s*(?:true|yes|on)\s*$", re.IGNORECASE | re.MULTILINE
)
# ai-memory's default tier when a write names none
# (``default_write_tier``, crates/ai-memory-mcp/src/admin.rs:8878).
_DEFAULT_TIER = "semantic"


def _declares_pinned(body: str) -> bool:
    """Whether the body's own leading frontmatter block asks for a pin.

    ai-memory reads ``pinned`` from the write payload only
    (``WritePageAdminRequest.pinned``, crates/ai-memory-mcp/src/admin.rs:
    8874-8876); a ``pinned: true`` line inside the body is inert there. The
    author's intent is honoured by sending the flag.
    """
    head = (body or "").lstrip()
    if not head.startswith("---"):
        return False
    end = head.find("\n---", 3)
    return bool(_PINNED_LINE_RE.search(head[3:end] if end >= 0 else ""))


def _coerce_tags(tags: Any) -> list[str]:
    """Tags as a list of strings, whatever shape the caller sent.

    The tool passes ``tags`` straight from the model, and ``list("deploy")``
    would store one tag per character. A lone string is one tag; anything
    that is not a string is dropped.
    """
    if isinstance(tags, str):
        return [tags] if tags.strip() else []
    if isinstance(tags, (list, tuple)):
        return [tag for tag in tags if isinstance(tag, str) and tag.strip()]
    return []


def _frontmatter(page: dict[str, Any] | None) -> dict[str, Any]:
    frontmatter = (page or {}).get("frontmatter")
    return frontmatter if isinstance(frontmatter, dict) else {}


def _page_matches(page: dict[str, Any] | None, payload: dict[str, Any]) -> bool:
    """Whether the live page already holds everything ``payload`` would write.

    The same fields ai-memory compares before it skips a new version: body,
    tags, tier and pin (crates/ai-memory-store/src/ops.rs:2314-2345). A body
    match alone is not enough: a tags-only change would look already written.
    """
    if page is None:
        return False
    live = _frontmatter(page)
    return (
        _same_body(page.get("body"), payload.get("body"))
        and list(live.get("tags") or []) == list(payload.get("tags") or [])
        and str(live.get("tier") or _DEFAULT_TIER) == str(payload.get("tier") or _DEFAULT_TIER)
        and (live.get("pinned") is True) == bool(payload.get("pinned"))
    )


def _same_body(left: Any, right: Any) -> bool:
    # The server re-emits the markdown file, which can change surrounding
    # whitespace; the content is what identifies a version.
    return str(left or "").strip() == str(right or "").strip()


def normalise_page_path(path: str, *, ensure_md: bool = True) -> str:
    """The canonical wiki path for ``path``: one live page per fact.

    ai-memory keys a page by its literal path, and its uniqueness index is
    ``(workspace_id, project_id, path) WHERE is_latest = 1``
    (crates/ai-memory-store/migrations/V01__init.sql:46). ``_rules/x`` and
    ``_rules/x.md`` are therefore two live pages for one fact, and a write
    using the other spelling supersedes nothing. The server cannot fix this on
    its side: it keeps whatever path it is given.

    The same server *rejects* a leading ``/``, a backslash, an empty segment
    (``//``) and any ``.``/``..`` segment (``PagePath::new``,
    crates/ai-memory-core/src/ids.rs:119-170), so those spellings used to come
    back as a remote 400. They are rewritten here instead, except ``..``,
    which would point outside the wiki and is refused, like an empty path or a
    Windows drive prefix.

    ``ensure_md=False`` returns the cleaned path without appending the
    suffix: the spelling a page written before 0.3.0 may still live under.

    Raises ``ValueError`` for a path that cannot be made canonical.
    """
    text = str(path or "").strip().replace("\\", "/")
    if _WINDOWS_DRIVE_RE.match(text):
        raise ValueError(f"page path must be relative to the wiki: {path!r}")
    segments = [segment for segment in text.split("/") if segment and segment != "."]
    if ".." in segments:
        raise ValueError(f"page path must stay inside the wiki: {path!r}")
    text = "/".join(segments)
    if not text:
        raise ValueError("page path is empty")
    if ensure_md and not text.lower().endswith(".md"):
        text += ".md"
    return text


def _cleartext_remote(base_url: str) -> bool:
    """Whether *base_url* is plain ``http://`` to a host that is not loopback."""
    import ipaddress
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(base_url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return False
    if parts.scheme.lower() != "http" or not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return False
    try:
        return not ipaddress.ip_address(host).is_loopback
    except ValueError:
        return True  # a DNS name other than localhost


class AiMemoryClient:
    def __init__(self, config: AiMemoryConfig) -> None:
        self.config = config
        self._base = config.server_url.rstrip("/")
        headers: dict[str, str] = {"Content-Type": "application/json"}
        token = config.auth_token or config.api_key
        if token:
            headers["Authorization"] = f"Bearer {token}"
            if _cleartext_remote(self._base):
                log.warning(
                    "ai-memory: an auth token is configured but %s is plain http to "
                    "a host that is not loopback; the token travels unencrypted. "
                    "Use https, or a loopback address.",
                    self._base,
                )
        self._transport: Any = None
        self._client = httpx.Client(headers=headers)
        self._consecutive_failures = 0
        self._blocked_until = 0.0
        self._last_failure = ""
        # Where undeliverable hook events are spooled. None disables the
        # spool; the provider sets it from the Hermes profile directory.
        self._spool_dir: Path | None = None
        self._draining = False
        # Per-client event counter, used to mint a stable retry identity.
        self._lock = threading.Lock()
        # One lock per page, so read -> compare -> POST is atomic per page.
        # Keyed by (workspace, project, canonical path): ``x`` and ``x.md``
        # share a key, and only the ``x`` spelling can resolve to a legacy
        # page, so one key covers every spelling of the same page. The map
        # grows with the distinct pages a process writes, which is small.
        self._page_locks: dict[tuple[str, str, str], threading.Lock] = {}

    def close(self) -> None:
        """Close the pooled HTTP connections. The client is unusable after."""
        self._client.close()

    def last_failure(self) -> str:
        """Transport failure pausing this client, or ``""`` while it is healthy."""
        return self._last_failure if self._is_blocked() else ""

    def _is_blocked(self) -> bool:
        """Whether the pause window is still open; expires into a fresh attempt."""
        if not self._blocked_until:
            return False
        if time.monotonic() >= self._blocked_until:
            self._blocked_until = 0.0
            self._consecutive_failures = 0
            self._last_failure = ""
            return False
        return True

    def _record_failure(self, exc: Exception) -> None:
        self._consecutive_failures += 1
        self._last_failure = f"{type(exc).__name__}: {exc}"
        if self._consecutive_failures >= FAILURE_THRESHOLD:
            self._blocked_until = time.monotonic() + COOLDOWN_SECONDS
            log.warning(
                "ai-memory unreachable (%d consecutive failures, %s); pausing requests for %.0fs",
                self._consecutive_failures,
                self._last_failure,
                COOLDOWN_SECONDS,
            )

    def _record_success(self) -> None:
        self._consecutive_failures = 0
        self._blocked_until = 0.0
        self._last_failure = ""

    def _request(
        self, method: str, path: str, *, count_failure: bool = True, **kwargs: Any
    ) -> httpx.Response:
        """One HTTP request through the failure breaker.

        ``count_failure=False`` is for advisory calls (the read around a
        write): a paused client still refuses them, but their outcome neither
        trips nor clears the breaker, so a write does not pay twice against a
        down server.
        """
        if self._is_blocked():
            raise RuntimeError(f"ai-memory requests paused: {self._last_failure}")
        url = f"{self._base}{path}"
        extra_headers = kwargs.pop("headers", {})
        headers = {**self._client.headers, **extra_headers}
        timeout = kwargs.pop("timeout", SEARCH_TIMEOUT)
        try:
            if self._transport:
                with httpx.Client(transport=self._transport, timeout=timeout) as c:
                    response = c.request(method, url, headers=headers, **kwargs)
            else:
                response = self._client.request(
                    method, url, headers=headers, timeout=timeout, **kwargs
                )
        except Exception as exc:
            if count_failure:
                self._record_failure(exc)
            raise
        if count_failure:
            self._record_success()
        return response

    def search(
        self,
        query: str,
        workspace: str | None = None,
        project: str | None = None,
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        """Full-text search the ai-memory wiki.

        ``GET /admin/search?q=&limit=`` is the right route because it is
        always mounted: the admin router is merged into every serving
        surface (``serve.rs:1908``). The ``POST /api/v1/search`` route this
        used to call does exist (``crates/ai-memory-web/src/routes/api.rs:
        41-43``), but the ``/api/v1`` router is only mounted when the server
        is started with ``--enable-api`` or ``--enable-web``
        (``serve.rs:1873``), both off by default — so it 404s on a default
        install, which is why we do not use it.

        Contract re-verified against ai-memory 3.6.7 (3.x); the route and
        response shape below are unchanged from 1.28.1.

        Scope is all-or-nothing. ai-memory resolves a project *within* a
        workspace, so a lone ``project=`` has no workspace to resolve
        against, and passing only one of the pair is rejected outright:
        ``GET /admin/search`` answers HTTP 400 ``"workspace and project must
        be provided together"``
        (``crates/ai-memory-mcp/src/admin.rs:1775-1778``). Passing neither
        searches globally, across every project — which is what cross-agent
        recall needs.
        """
        params: dict[str, Any] = {"q": query, "limit": limit}
        if workspace and project:
            params["workspace"] = workspace
            params["project"] = project
        r = self._request("GET", "/admin/search", params=params, timeout=SEARCH_TIMEOUT)
        r.raise_for_status()
        data = r.json()
        if isinstance(data, dict):
            data = data.get("results", data.get("pages", []))
        if not isinstance(data, list):
            log.warning("search response has unexpected type: %s", type(data).__name__)
            return []
        return [item for item in data if isinstance(item, dict)][:limit]

    def read_page(self, path: str, workspace: str, project: str) -> dict[str, Any] | None:
        """One page, or ``None`` when it does not exist.

        ``GET /admin/read-page`` takes ``workspace`` and ``project`` as
        required strings plus a ``path`` (crates/ai-memory-mcp/src/admin.rs:
        2186-2198) and answers ``{path, workspace, project, title, body,
        frontmatter, served_from?, expired?}`` - there is no ``page_id``
        (admin.rs:2200-2214). A missing page and an unknown project are both
        404 (admin.rs:2216-2345, 2436).
        """
        params = {"workspace": workspace, "project": project, "path": path}
        r = self._request(
            "GET", "/admin/read-page", params=params, timeout=READ_TIMEOUT, count_failure=False
        )
        if r.status_code == 404:
            return None
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, dict) else None

    def _read_quietly(
        self, path: str, workspace: str, project: str
    ) -> tuple[bool, dict[str, Any] | None]:
        """``(known, page)``: a read that can never fail the write around it.

        ``known`` is False when the read itself failed, so "the page does not
        exist" (``(True, None)``) is never confused with "we could not tell".
        """
        try:
            return True, self.read_page(path, workspace, project)
        except Exception:
            log.debug("ai-memory read-back failed for %s", path, exc_info=True)
            return False, None

    def write_page(
        self,
        path: str,
        body: str,
        tags: list[str] | None = None,
        tier: str | None = None,
        pinned: bool | None = None,
        workspace: str = "",
        project: str = "",
        *,
        honour_body_pin: bool = True,
    ) -> dict[str, Any]:
        """Write or update one page, and report what actually happened.

        Beyond the raw POST:

        - the path is canonical (``normalise_page_path``);
        - a pin survives the rewrite. ai-memory's ``pinned`` defaults to false
          and a write without it REMOVES the pin from the page
          (``canonicalize_index_frontmatter``,
          crates/ai-memory-wiki/src/wiki.rs:4496-4515), so a pin already on
          the live page, or declared in the body's own frontmatter, is sent;
        - a write that would change nothing is not sent. The store already
          skips an identical version (crates/ai-memory-store/src/ops.rs:
          2314-2345), but only when tags, tier and pin match too. The skip
          here applies the same rule to what this client can see, so a
          tags-only or tier-only change is still written;
        - a timeout is resolved by reading the page back: a write that landed
          is reported as landed, and a lost one is resent once with the full
          payload. A resend of a write that did land is harmless, because the
          store skips the identical version;
        - the result says whether the page ``existed`` and how long it was
          (``previous_chars``), so the caller can tell an update from a new
          page.

        A failed read never turns a write into an error: the write then goes
        ahead exactly as it would have without the read.

        ``honour_body_pin=False`` ignores a ``pinned: true`` line in the
        body's frontmatter, so only the live page's pin (or an explicit
        ``pinned``) decides. The model's ``ai_memory_write`` uses it: the tool
        has no pin parameter, and a pinned page reaches every later session's
        brief.
        """
        # ai-memory's ``WritePageAdminRequest`` declares ``workspace`` and
        # ``project`` as required strings, not options
        # (``crates/ai-memory-mcp/src/admin.rs:8845-8849``), so a missing
        # field is an Axum JSON rejection (422). Always send both and fail
        # here, where the message names the problem, rather than leaving the
        # caller to decode a remote 422.
        workspace = workspace or ""
        project = project or ""
        if not workspace.strip() or not project.strip():
            raise ValueError("write_page requires both workspace and project")
        canonical = normalise_page_path(path)
        with self._page_lock(workspace, project, canonical):
            return self._write_page_locked(
                path, canonical, body, tags, tier, pinned, workspace, project,
                honour_body_pin=honour_body_pin,
            )

    def _page_lock(self, workspace: str, project: str, canonical: str) -> threading.Lock:
        """The lock serialising writes to one page.

        The read before a write decides whether to keep a pin and whether
        the write is a no-op. Without the lock, two background mirror writes
        to the same page could interleave: the second read stale state, judged
        its write unchanged and skipped it, and the first then landed. The
        newest content was lost.

        ``threading.Lock`` is not FIFO, so two writes queued at the same
        moment may still land in either order, as before verified writes.
        The lock removes the stale-read skip, not that ordering.
        """
        key = (workspace, project, canonical)
        with self._lock:
            lock = self._page_locks.get(key)
            if lock is None:
                lock = self._page_locks[key] = threading.Lock()
            return lock

    def _write_page_locked(
        self,
        path: str,
        canonical: str,
        body: str,
        tags: list[str] | None,
        tier: str | None,
        pinned: bool | None,
        workspace: str,
        project: str,
        *,
        honour_body_pin: bool = True,
    ) -> dict[str, Any]:
        tag_list = _coerce_tags(tags)

        known, existing = self._read_quietly(canonical, workspace, project)
        bare = normalise_page_path(path, ensure_md=False)
        if known and existing is None and bare != canonical:
            # Before canonical paths, ``_rules/x`` was stored literally. Writing
            # ``_rules/x.md`` next to it would leave the old page live and never
            # superseded - the duplicate canonical paths exist to prevent. So a
            # page that only exists under the legacy spelling is updated there.
            # One extra read, and only when the ``.md`` page does not exist; a
            # failed read leaves the write on the canonical path.
            known, legacy = self._read_quietly(bare, workspace, project)
            if legacy is not None:
                canonical, existing = bare, legacy
        live = _frontmatter(existing)
        # ``None`` (the default) keeps the pin: the live page's, or one the
        # body's frontmatter declares. An explicit ``True``/``False`` is the
        # caller's decision and wins over both, so a page can be unpinned.
        if pinned is None:
            pin = (honour_body_pin and _declares_pinned(body)) or live.get("pinned") is True
        else:
            pin = pinned

        payload: dict[str, Any] = {
            "path": canonical,
            "body": body,
            "workspace": workspace,
            "project": project,
        }
        if tag_list:
            payload["tags"] = tag_list
        if tier:
            payload["tier"] = tier
        if pin:
            payload["pinned"] = True

        report: dict[str, Any] = {}
        if known:
            report["existed"] = existing is not None
        if existing is not None:
            report["previous_chars"] = len(str(existing.get("body") or ""))
            if _page_matches(existing, payload):
                return {"ok": True, "path": canonical, "unchanged": True, **report}

        result = self._post_write(payload)
        # The server echoes the path it stored (WritePageResponse,
        # crates/ai-memory-mcp/src/admin.rs:8878-8890); without an echo, the
        # path sent is the one stored.
        result.setdefault("path", canonical)
        result.update(report)
        return result

    def _post_write(self, payload: dict[str, Any]) -> dict[str, Any]:
        """POST the write; on a timeout, read back before resending once."""
        try:
            r = self._request("POST", "/admin/write-page", json=payload, timeout=WRITE_TIMEOUT)
        except httpx.TimeoutException:
            known, landed = self._read_quietly(
                payload["path"], payload["workspace"], payload["project"]
            )
            if _page_matches(landed, payload):
                log.warning("ai-memory write timed out after landing: %s", payload["path"])
                # read-page has no page_id, so success is stated explicitly.
                return {"ok": True, "path": payload["path"], "recovered_after_timeout": True}
            if not known:
                # The server answered neither the write nor the read: a resend
                # would most likely time out too, and cost the turn another
                # WRITE_TIMEOUT. Report the original timeout instead.
                raise
            log.warning("ai-memory write timed out without landing; resending %s", payload["path"])
            r = self._request("POST", "/admin/write-page", json=payload, timeout=WRITE_TIMEOUT)
        r.raise_for_status()
        data = r.json()
        return dict(data) if isinstance(data, dict) else {}

    def status(self) -> dict[str, Any]:
        r = self._request("GET", "/admin/status", timeout=SEARCH_TIMEOUT)
        r.raise_for_status()
        data = r.json()
        return dict(data) if isinstance(data, dict) else {}

    def send_hook(
        self,
        event: str,
        session_id: str,
        payload: dict[str, Any] | None = None,
        workspace: str | None = None,
        project: str | None = None,
        cwd: str | None = None,
        timeout: float | None = None,
    ) -> None:
        params: dict[str, str] = {
            "event": event,
            "agent": "hermes",
        }
        if workspace:
            params["workspace"] = workspace
        if project:
            params["project"] = project
        # cwd travels with the event so the server can resolve the same scope a
        # shell-hook-driven agent would, and refresh the active project.
        if cwd:
            params["cwd"] = cwd
        if session_id:
            params["session_id"] = session_id
        # Forward the marker's routing params. Upstream documents this as a
        # contract (docs/marker-file.md): hook capture and handoff lookup send
        # the same set, and the delivery flags in particular are honoured only
        # when the CLIENT sends them - the server stores no per-project copy.
        if cwd:
            for key, value in marker_routing(cwd).items():
                if key in ("briefing", "briefing_budget"):
                    # The briefing pair belongs to the handoff fetch.
                    continue
                params.setdefault(key, value)
        body: dict[str, Any] = {}
        if payload:
            body = payload
        # A stable retry identity for this event. ai-memory claims the key
        # and the observation in one transaction, so a replay of a spooled
        # event is recognised instead of stored twice
        # (docs/external-lifecycle.md: "Stable retry identity"). The key is
        # random per event (see _ingest_key) - never derived from prompt
        # content - and is carried in the query so it survives the spool
        # round trip.
        ingest_key = self._ingest_key(event, session_id)
        if ingest_key:
            params["ingest_key"] = ingest_key
        # The full request URL, as the spool records it: the batch endpoint
        # reads the query for the event name and scope.
        request_url = self._hook_url(params)
        if self._is_blocked():
            # A paused client sends nothing, but the event is not dropped: it
            # is spooled like a failed delivery and replayed by the next drain
            # once the server answers again. Before, an event raised during the
            # 60s cooldown - a pre-compact checkpoint, a session end - was lost
            # without a trace.
            log.debug("ai-memory paused; spooling event=%s: %s", event, self._last_failure)
            self._spool_event(request_url, body)
            return
        try:
            r = self._request(
                "POST", "/hook", params=params, json=body, timeout=timeout or HOOK_TIMEOUT
            )
            # ai-memory answers 202 for anything it queues, including a
            # payload whose fields it does not recognise, so a bad shape
            # used to look identical to a good one. raise_for_status at
            # least surfaces transport- and route-level failures.
            r.raise_for_status()
        except Exception:
            log.warning("ai-memory hook failed for event=%s", event, exc_info=True)
            # ai-memory answers 202 BEFORE it persists, so an event that
            # fails here may or may not have been stored. Spool it and let
            # the drain reconcile: the batch endpoint reports a per-item
            # outcome, and a replayed event is recognised as such.
            self._spool_event(request_url, body)
            return
        # The server is reachable again: deliver whatever was spooled.
        self.drain_spool()

    def _ingest_key(self, event: str, session_id: str) -> str:
        """A fresh retry identity for one hook event.

        ai-memory dedupes on this key across a replay: the server claims the
        key and the observation in one transaction, so a spooled event that is
        re-sent after a failure is skipped rather than stored twice
        (docs/external-lifecycle.md, "Stable retry identity"). The key is
        stable across a replay because the spool stores the request URL that
        carries it.

        Each event gets a random UUID, as upstream's own hook client does
        (``uuid::Uuid::new_v4()``, hook.rs:2354). A key derived from the
        session and a per-client counter repeated across processes: a session
        resumed in a new process restarted the counter, and the server - which
        keeps keys for 30 days (``INGEST_KEY_TTL_MICROS``, ops.rs:3969) -
        skipped the new event as a replay. Keys accept 1-64 ASCII letters,
        digits, "_" or "-"; a UUID's 32 hex digits fit.
        """
        del event, session_id  # The identity no longer depends on them.
        return uuid.uuid4().hex

    def _hook_url(self, params: dict[str, str]) -> str:
        """The absolute hook URL for a set of query parameters.

        The values are percent-encoded: the batch endpoint re-parses the query
        itself, so a workspace or cwd containing "&", "#" or "+" would
        otherwise be split into different parameters.
        """
        query = "&".join(
            f"{quote(key, safe='')}={quote(value, safe='')}"
            for key, value in params.items()
            if value
        )
        return f"{self._base}/hook?{query}"

    def _spool_event(self, url: str, body: dict[str, Any]) -> None:
        """Record an undeliverable event on disk for a later drain."""
        if self._spool_dir is None:
            return
        if hook_spool.enqueue(self._spool_dir, url, body):
            log.info("ai-memory: spooled a hook event for later delivery")

    def drain_spool(self) -> int:
        """Deliver spooled events through ``POST /hook/batch``.

        The batch endpoint processes the events inline and answers with a
        per-item outcome, so an event the server discarded is distinguished
        from one it stored. Returns the number of events the server
        acknowledged.

        A transport failure charges no attempt: the events stay spooled and
        the next drain tries again. Only an item the server actually
        refused counts against the attempt budget.
        """
        # Claim the drain atomically and hold it until the acknowledged files
        # are removed and the refused ones charged. A second drain that
        # started in between would build a batch from the same files, send
        # them twice and charge them twice.
        with self._lock:
            spool_dir = self._spool_dir
            if spool_dir is None or self._draining:
                return 0
            self._draining = True
        try:
            return self._drain_once(spool_dir)
        finally:
            with self._lock:
                self._draining = False

    def _drain_once(self, spool_dir: Path) -> int:
        """One batch: build, send, acknowledge. The caller holds the drain."""
        items, paths = hook_spool.build_batch(spool_dir)
        if not items:
            return 0
        try:
            r = self._request(
                "POST", "/hook/batch", json=items, timeout=DRAIN_TIMEOUT
            )
        except Exception:
            # A transport failure charges no attempt: the events stay spooled
            # and the next drain retries them.
            log.warning("ai-memory: could not drain the hook spool", exc_info=True)
            return 0
        # Read the acknowledgements even on a partial failure. A saturated
        # batch answers 429 with a VALID ack body listing the indices it
        # already committed, and upstream documents exactly this: "Inspect
        # acknowledgements even on HTTP 429 or a partial failure"
        # (docs/external-lifecycle.md). Discarding the body would re-send
        # events the server already stored.
        try:
            ack = r.json()
        except ValueError:
            log.warning("ai-memory: the hook batch drain returned no JSON")
            return 0
        if r.status_code >= 400:
            log.warning(
                "ai-memory: the hook batch drain was refused with HTTP %s", r.status_code
            )
        accepted = self._acknowledged_indices(ack, len(items))
        # Only the acknowledged prefix is removed; anything past it stays
        # spooled for the next drain.
        delivered = [paths[i] for i in sorted(accepted) if i < len(paths)]
        hook_spool.acknowledge(delivered)
        refused = [paths[i] for i in range(len(paths)) if i not in accepted]
        hook_spool.count_attempt(refused)
        if delivered:
            log.info(
                "ai-memory: delivered %d spooled hook event(s)", len(delivered)
            )
        return len(delivered)

    @staticmethod
    def _acknowledged_indices(ack: Any, total: int) -> set[int]:
        """Which batch items the server acknowledged.

        A newer server reports ``accepted_indices`` so a non-contiguous skip
        (a per-source rate limit) is not charged against the wrong event. An
        older one reports only ``accepted``, the contiguous leading prefix.
        """
        if isinstance(ack, dict):
            indices = ack.get("accepted_indices")
            if isinstance(indices, list):
                return {i for i in indices if isinstance(i, int) and 0 <= i < total}
            accepted = ack.get("accepted")
            if isinstance(accepted, int):
                return set(range(max(0, min(accepted, total))))
        return set()

    def fetch_handoff(
        self,
        agent: str = "hermes",
        cwd: str | None = None,
        workspace: str | None = None,
        project: str | None = None,
    ) -> str | None:
        params: dict[str, str] = {"agent": agent}
        if cwd:
            params["cwd"] = cwd
            # The marker's routing params, the same set the hook request
            # sends (docs/marker-file.md).
            for key, value in marker_routing(cwd).items():
                params.setdefault(key, value)
            briefing = marker_briefing(cwd)
            if briefing.get("inject_on_session_start", "").lower() in ("1", "true", "yes", "on"):
                # ai-memory only appends the project brief (pinned/_rules_/
                # _slots_ pages) when the client forwards the marker's opt-in;
                # the hook clients do, this provider predates it.
                params["briefing"] = briefing["inject_on_session_start"]
                if briefing.get("max_chars"):
                    params["briefing_budget"] = briefing["max_chars"]
        if workspace:
            params["workspace"] = workspace
        if project:
            params["project"] = project
        r = self._request("GET", "/handoff", params=params, timeout=HANDOFF_TIMEOUT)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        # ai-memory 3.x (verified against 3.6.7) returns the handoff as a
        # markdown block, not a JSON envelope: r.json() raised here on every
        # call.
        text = (r.text or "").strip()
        return text or None
