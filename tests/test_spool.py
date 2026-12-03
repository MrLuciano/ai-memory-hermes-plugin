"""The durable hook spool: an undeliverable event is kept and later delivered."""
from __future__ import annotations

import json
import os
import stat
import threading
import time
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
import spool
from client import AiMemoryClient
from config import AiMemoryConfig


def _client(handler: Callable[[httpx.Request], httpx.Response], home: str) -> AiMemoryClient:
    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374", auth_token="SECRET"))
    client._transport = httpx.MockTransport(handler)
    client._spool_dir = spool.spool_dir(home)
    return client


def test_spool_file_holds_the_url_and_body_but_not_the_token(tmp_path: Path) -> None:
    """A spool file never holds a credential."""
    sd = spool.spool_dir(str(tmp_path))
    assert spool.enqueue(sd, "http://x:49374/hook?event=user-prompt-submit", {"prompt": "hi"})
    files = list(sd.glob("*.json"))
    assert len(files) == 1
    content = files[0].read_text()
    assert "SECRET" not in content
    entry = json.loads(content)
    assert entry["url"] == "http://x:49374/hook?event=user-prompt-submit"
    assert entry["body"] == {"prompt": "hi"}
    assert entry["attempts"] == 0


def test_enqueue_is_atomic(tmp_path: Path) -> None:
    """No temporary file is left behind."""
    sd = spool.spool_dir(str(tmp_path))
    spool.enqueue(sd, "http://x/hook?event=a", {"b": 1})
    assert not list(sd.glob("*.tmp"))


def test_failed_hook_is_spooled(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    client = _client(handler, str(tmp_path))
    client.send_hook("user-prompt-submit", "s1", {"prompt": "hi"},
                     workspace="w", project="p")
    files = list(spool.spool_dir(str(tmp_path)).glob("*.json"))
    assert len(files) == 1
    entry = json.loads(files[0].read_text())
    assert "event=user-prompt-submit" in entry["url"]
    assert "workspace=w" in entry["url"]
    assert entry["body"] == {"prompt": "hi"}


def test_next_successful_hook_drains_the_spool(tmp_path: Path) -> None:
    """The spooled event is delivered through POST /hook/batch."""
    seen: list[httpx.Request] = []
    state = {"first": True}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/hook":
            if state["first"]:
                state["first"] = False
                raise httpx.ConnectError("refused")
            return httpx.Response(202, text="queued")
        items = json.loads(request.content)
        return httpx.Response(200, json={
            "accepted": len(items),
            "results": [{"index": i, "outcome": "stored"} for i in range(len(items))],
        })

    client = _client(handler, str(tmp_path))
    client.send_hook("user-prompt-submit", "s1", {"prompt": "first"},
                     workspace="w", project="p")
    assert len(list(spool.spool_dir(str(tmp_path)).glob("*.json"))) == 1

    client.send_hook("user-prompt-submit", "s1", {"prompt": "second"},
                     workspace="w", project="p")

    batches = [r for r in seen if r.url.path == "/hook/batch"]
    assert len(batches) == 1
    items = json.loads(batches[0].content)
    assert len(items) == 1
    assert items[0]["body"] == {"prompt": "first"}
    assert "event=user-prompt-submit" in items[0]["url"]
    # The drained event is removed from the spool.
    assert not list(spool.spool_dir(str(tmp_path)).glob("*.json"))


def test_a_refused_batch_keeps_the_event_and_counts_an_attempt(tmp_path: Path) -> None:
    """An event the server did not acknowledge stays spooled."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/hook":
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={"accepted": 0, "results": []})

    client = _client(handler, str(tmp_path))
    client.send_hook("user-prompt-submit", "s1", {"prompt": "hi"})
    client.drain_spool()
    files = list(spool.spool_dir(str(tmp_path)).glob("*.json"))
    assert len(files) == 1
    assert json.loads(files[0].read_text())["attempts"] == 1


def test_a_transport_failure_charges_no_attempt(tmp_path: Path) -> None:
    """An endpoint outage must not burn the attempt budget."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    client = _client(handler, str(tmp_path))
    client.send_hook("user-prompt-submit", "s1", {"prompt": "hi"})
    client.drain_spool()
    files = list(spool.spool_dir(str(tmp_path)).glob("*.json"))
    assert json.loads(files[0].read_text())["attempts"] == 0


def test_acknowledged_indices_honours_a_non_contiguous_skip(tmp_path: Path) -> None:
    """A newer server reports accepted_indices, so a skipped item is not lost."""
    assert AiMemoryClient._acknowledged_indices(
        {"accepted": 1, "accepted_indices": [0, 2]}, 3) == {0, 2}
    # An older server reports only the contiguous leading prefix.
    assert AiMemoryClient._acknowledged_indices({"accepted": 2}, 3) == {0, 1}
    assert AiMemoryClient._acknowledged_indices({}, 3) == set()


def test_expired_and_exhausted_events_are_dropped(tmp_path: Path) -> None:
    """An event that can never be delivered is not retried forever."""
    sd = spool.spool_dir(str(tmp_path))
    spool.enqueue(sd, "http://x/hook?event=old", {"b": 1})
    spool.enqueue(sd, "http://x/hook?event=new", {"b": 2})
    files = sorted(sd.glob("*.json"))
    # Make the first one ancient.
    entry = json.loads(files[0].read_text())
    entry["created_ms"] = 1
    files[0].write_text(json.dumps(entry))
    items, used = spool.build_batch(sd)
    assert len(items) == 1
    assert used == [files[1]]


def test_a_corrupt_spool_file_does_not_block_the_drain(tmp_path: Path) -> None:
    """One unreadable entry must not stop the others from draining."""
    sd = spool.spool_dir(str(tmp_path))
    spool.enqueue(sd, "http://x/hook?event=good", {"b": 1})
    corrupt = sd / "0000000000000-0000000000000001.json"
    corrupt.write_text("{not json")
    items, used = spool.build_batch(sd)
    assert len(items) == 1
    assert not corrupt.exists()


def test_the_spool_is_disabled_without_a_profile_directory(tmp_path: Path) -> None:
    """With no spool directory the client drops the event rather than guessing."""
    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
    assert client._spool_dir is None


def test_the_spool_lives_beside_the_profile_config(tmp_path: Path) -> None:
    """The spool is inside the Hermes profile, so it is removed with it."""
    assert spool.spool_dir("/home/u/.hermes") == Path(
        "/home/u/.hermes/.ai-memory-hook-spool")


def test_the_provider_drains_the_spool_at_session_end(tmp_path: Path) -> None:
    """The session boundary drains the spool, like upstream's own hook client."""
    import provider as provider_module

    home = str(tmp_path)
    sd = spool.spool_dir(home)
    spool.enqueue(sd, "http://x:49374/hook?event=user-prompt-submit", {"prompt": "hi"})

    drained: list[int] = []

    class FakeClient:
        _spool_dir = sd

        def drain_spool(self) -> int:
            drained.append(1)
            return 1

        def fetch_handoff(self, **kwargs: object) -> None:
            return None

        def search(self, **kwargs: object) -> list[dict[str, object]]:
            return []

        def write_page(self, **kwargs: object) -> dict[str, str]:
            return {"page_id": "p"}

        def send_hook(self, **kwargs: object) -> None:
            return None

        def status(self) -> dict[str, object]:
            return {}

    p = provider_module.AiMemoryProvider(config=AiMemoryConfig(search_scope="global"))
    p._client = FakeClient()
    p._hermes_home = home
    p.on_session_end([])
    p.shutdown()
    assert drained, "the spool was not drained at the session boundary"


def test_a_spooled_event_is_visible_to_the_drain(tmp_path: Path) -> None:
    """An enqueued event must be found by the drain.

    The sequence in the filename is written in HEX, so a pattern that only
    accepts decimal digits would make every spooled event invisible and the
    spool silently useless.
    """
    sd = spool.spool_dir(str(tmp_path))
    spool.enqueue(sd, "http://x/hook?event=e", {"b": 1})
    files = list(sd.glob("*.json"))
    assert files, "enqueue wrote nothing"
    # The sequence part is hex.
    assert any(ch in files[0].stem.split("-")[1] for ch in "abcdef")
    items, used = spool.build_batch(sd)
    assert len(items) == 1
    assert used == files
    assert spool.spool_health(sd)["pending"] == 1


# --- I/O failures: the spool must degrade, never raise into the hook path ---


def _entry_files(sd: Path) -> list[Path]:
    return sorted(sd.glob("*.json"))


def test_enqueue_reports_an_uncreatable_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(self: Path, *args: object, **kwargs: object) -> None:
        raise PermissionError("read-only profile")

    monkeypatch.setattr(Path, "mkdir", refuse)
    assert spool.enqueue(tmp_path / "spool", "http://x/hook?event=e", {"b": 1}) is False


def test_enqueue_cleans_up_after_a_failed_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A full disk mid-write leaves neither the event nor its temporary file."""
    sd = spool.spool_dir(str(tmp_path))

    def full_disk(fd: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(spool.os, "fsync", full_disk)
    assert spool.enqueue(sd, "http://x/hook?event=e", {"b": 1}) is False
    assert list(sd.iterdir()) == []


def test_enqueue_survives_a_failed_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sd = spool.spool_dir(str(tmp_path))

    def fail_replace(src: object, dst: object) -> None:
        raise OSError("rename refused")

    def fail_unlink(self: Path, missing_ok: bool = False) -> None:
        raise OSError("unlink refused")

    monkeypatch.setattr(spool.os, "replace", fail_replace)
    monkeypatch.setattr(Path, "unlink", fail_unlink)
    assert spool.enqueue(sd, "http://x/hook?event=e", {"b": 1}) is False


@pytest.mark.parametrize(
    "content",
    ['["a", "list"]', '{"body": {}}', '{"url": 3, "body": {}}', '{"url": "http://x/hook"}'],
)
def test_malformed_entries_are_dropped(tmp_path: Path, content: str) -> None:
    """Valid JSON of the wrong shape is as undeliverable as a corrupt file."""
    sd = spool.spool_dir(str(tmp_path))
    sd.mkdir(parents=True)
    bad = sd / "1-1.json"
    bad.write_text(content)
    assert spool.build_batch(sd) == ([], [])
    assert not bad.exists()


def test_pending_ignores_foreign_files_and_directories(tmp_path: Path) -> None:
    sd = spool.spool_dir(str(tmp_path))
    spool.enqueue(sd, "http://x/hook?event=e", {"b": 1})
    (sd / "notes.txt").write_text("not an event")
    (sd / "1-1.json.tmp").write_text("{}")
    (sd / "2-2.json").mkdir()
    assert spool.pending(sd) == _entry_files(sd)[:1]
    assert len(spool.pending(sd)) == 1


def test_pending_of_a_missing_or_unreadable_directory_is_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert spool.pending(tmp_path / "absent") == []
    sd = spool.spool_dir(str(tmp_path))
    sd.mkdir(parents=True)

    def refuse(self: Path) -> object:
        raise PermissionError("no read access")

    monkeypatch.setattr(Path, "iterdir", refuse)
    assert spool.pending(sd) == []


def test_a_batch_respects_the_item_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Events past the cap stay spooled for the next drain, in order."""
    monkeypatch.setattr(spool, "MAX_BATCH_ITEMS", 2)
    sd = spool.spool_dir(str(tmp_path))
    for n in range(3):
        spool.enqueue(sd, f"http://x/hook?event=e{n}", {"n": n})
    items, used = spool.build_batch(sd)
    assert [item["body"] for item in items] == [{"n": 0}, {"n": 1}]
    assert used == _entry_files(sd)[:2]


def test_a_batch_respects_the_byte_cap_but_always_takes_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One oversized event still drains alone, so it cannot block the spool."""
    monkeypatch.setattr(spool, "MAX_BATCH_BYTES", 10)
    sd = spool.spool_dir(str(tmp_path))
    spool.enqueue(sd, "http://x/hook?event=big", {"text": "x" * 100})
    spool.enqueue(sd, "http://x/hook?event=next", {"text": "y"})
    items, used = spool.build_batch(sd)
    assert len(items) == 1
    assert items[0]["body"] == {"text": "x" * 100}


def test_a_non_object_body_is_sent_as_an_empty_body(tmp_path: Path) -> None:
    sd = spool.spool_dir(str(tmp_path))
    sd.mkdir(parents=True)
    (sd / "1-1.json").write_text(json.dumps({
        "url": "http://x/hook?event=e", "body": "text", "created_ms": int(time.time() * 1000),
    }))
    items, _ = spool.build_batch(sd)
    assert items == [{"url": "http://x/hook?event=e", "body": {}}]


def test_an_exhausted_event_is_dropped_even_if_the_unlink_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sd = spool.spool_dir(str(tmp_path))
    sd.mkdir(parents=True)
    (sd / "1-1.json").write_text(
        json.dumps({"url": "http://x/hook", "body": {}, "created_ms": 0,
                    "attempts": spool.MAX_ATTEMPTS})
    )
    (sd / "2-2.json").write_text("{corrupt")

    def refuse(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr(Path, "unlink", refuse)
    assert spool.build_batch(sd) == ([], [])


def test_acknowledge_tolerates_a_file_already_gone(tmp_path: Path) -> None:
    spool.acknowledge([tmp_path / "1-1.json"])


def test_count_attempt_increments_and_skips_corrupt_entries(tmp_path: Path) -> None:
    sd = spool.spool_dir(str(tmp_path))
    spool.enqueue(sd, "http://x/hook?event=e", {"b": 1})
    good = _entry_files(sd)[0]
    corrupt = sd / "0-0.json"
    corrupt.write_text("{corrupt")
    spool.count_attempt([good, corrupt])
    assert json.loads(good.read_text())["attempts"] == 1
    assert corrupt.read_text() == "{corrupt"


def test_count_attempt_survives_a_failed_rewrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The attempt is simply not recorded; the event stays spooled unchanged."""
    sd = spool.spool_dir(str(tmp_path))
    spool.enqueue(sd, "http://x/hook?event=e", {"b": 1})
    good = _entry_files(sd)[0]

    def full_disk(fd: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(spool.os, "fsync", full_disk)
    spool.count_attempt([good])
    assert json.loads(good.read_text())["attempts"] == 0


# --- #27 finding 6: an event raised while the client is paused is spooled ---


def _paused(client: AiMemoryClient) -> None:
    client._last_failure = "ConnectError: refused"
    client._blocked_until = time.monotonic() + 60


def test_a_hook_raised_while_paused_is_spooled_not_dropped(tmp_path: Path) -> None:
    """A pre-compact checkpoint during the cooldown used to vanish without a trace."""
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(202)

    client = _client(handler, str(tmp_path))
    _paused(client)
    client.send_hook("pre-compact", "s1", {"session_id": "s1"}, workspace="w", project="p")

    assert sent == []  # still no request while paused
    files = list(spool.spool_dir(str(tmp_path)).glob("*.json"))
    assert len(files) == 1
    entry = json.loads(files[0].read_text())
    assert "event=pre-compact" in entry["url"]
    assert "ingest_key=" in entry["url"]
    assert entry["body"] == {"session_id": "s1"}


def test_a_paused_event_without_a_spool_is_dropped_quietly(tmp_path: Path) -> None:
    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
    client._transport = httpx.MockTransport(lambda request: httpx.Response(202))
    _paused(client)
    client.send_hook("session-end", "s1", {"session_id": "s1"})
    assert not spool.spool_dir(str(tmp_path)).exists()


def test_an_event_spooled_while_paused_is_drained_once_the_server_answers(
    tmp_path: Path,
) -> None:
    batches: list[list[dict[str, object]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/hook/batch":
            items = json.loads(request.content)
            batches.append(items)
            return httpx.Response(200, json={"accepted": len(items)})
        return httpx.Response(202)

    client = _client(handler, str(tmp_path))
    _paused(client)
    client.send_hook("pre-compact", "s1", {"session_id": "s1"})
    client._blocked_until = time.monotonic() - 1  # the cooldown expires
    client.send_hook("user-prompt-submit", "s1", {"prompt": "next"})

    assert len(batches) == 1
    assert "event=pre-compact" in str(batches[0][0]["url"])
    assert list(spool.spool_dir(str(tmp_path)).glob("*.json")) == []


# --- S6 / Q6 (#30): private files, unique names, one drain at a time ---


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_spool_files_are_private(tmp_path: Path) -> None:
    sd = spool.spool_dir(str(tmp_path))
    assert spool.enqueue(sd, "http://x/hook?event=e", {"prompt": "secret"})
    (path,) = spool.pending(sd)
    assert stat.S_IMODE(sd.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_an_existing_spool_directory_is_tightened(tmp_path: Path) -> None:
    sd = spool.spool_dir(str(tmp_path))
    sd.mkdir(mode=0o755)
    os.chmod(sd, 0o755)
    assert spool.enqueue(sd, "http://x/hook?event=e", {"b": 1})
    assert stat.S_IMODE(sd.stat().st_mode) == 0o700


def test_concurrent_enqueues_lose_nothing(tmp_path: Path) -> None:
    sd = spool.spool_dir(str(tmp_path))
    start = threading.Barrier(50)

    def spool_one(index: int) -> None:
        start.wait()
        spool.enqueue(sd, f"http://x/hook?event=e{index}", {"i": index})

    threads = [threading.Thread(target=spool_one, args=(i,)) for i in range(50)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(spool.pending(sd)) == 50


def test_two_processes_never_share_a_spool_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two processes on one profile, same millisecond, same sequence number."""
    sd = spool.spool_dir(str(tmp_path))
    monkeypatch.setattr(spool.time, "time", lambda: 1_700_000_000.0)
    for pid in (1111, 2222):
        monkeypatch.setattr(spool, "_SEQ", 0)
        monkeypatch.setattr(spool.os, "getpid", lambda pid=pid: pid)
        assert spool.enqueue(sd, "http://x/hook?event=e", {"pid": pid})
    assert len(spool.pending(sd)) == 2


def test_count_attempt_does_not_recreate_an_acknowledged_file(tmp_path: Path) -> None:
    sd = spool.spool_dir(str(tmp_path))
    assert spool.enqueue(sd, "http://x/hook?event=e", {"b": 1})
    (path,) = spool.pending(sd)
    spool.acknowledge([path])
    spool.count_attempt([path])
    assert not path.exists()


def test_two_concurrent_drains_send_a_batch_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A drain holds the spool until its acknowledgements are applied.

    A second drain that starts after the first one's POST returned, but
    before its acknowledgements removed the files, must not resend them.
    """
    sd = spool.spool_dir(str(tmp_path))
    assert spool.enqueue(sd, "http://x/hook?event=e", {"b": 1})
    batches: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        batches.append(request.content)
        return httpx.Response(200, json={"accepted": 1})

    client = AiMemoryClient(AiMemoryConfig(server_url="http://x:49374"))
    client._transport = httpx.MockTransport(handler)
    client._spool_dir = sd
    acknowledge = spool.acknowledge
    second: list[int] = []

    def racing_acknowledge(paths: list[Path]) -> None:
        second.append(client.drain_spool())  # another thread's drain, right now
        acknowledge(paths)

    monkeypatch.setattr(spool, "acknowledge", racing_acknowledge)
    assert client.drain_spool() == 1
    assert second == [0]
    assert len(batches) == 1
