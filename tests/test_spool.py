"""The durable hook spool: an undeliverable event is kept and later delivered."""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import httpx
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
