"""Hub transfers stream, so the limit can be 5 GB (stage 335).

Until stage 335 every transfer between the agent and the user's JupyterHub read the whole file
into memory and sent it as one base64 JSON body, capped at 50 MB. At 5 GB that is about 12 GB of
agent memory per file, so a raised limit needs uploads in pieces (jupyter_server's chunked save)
and downloads streamed to disk. A real server runs both in test_real_jupyter_server.py.
"""
import base64

import pytest

from agent_runtime import turn_control
from agent_runtime.plugins.packages.platform_jupyter import hub as hubmod
from agent_runtime.plugins.packages.platform_jupyter import hub_files, hub_plugins, hub_run
from agent_runtime.plugins.packages import platform_jupyter as pj


class Recorder:
    """An injected transport that keeps the PUT bodies and refuses any over ``refuse_over``."""

    def __init__(self, refuse_over=None):
        self.puts, self.refuse_over = [], refuse_over

    def __call__(self, method, url, body):
        if method == "PUT":
            raw = base64.b64decode(body["content"])
            if self.refuse_over is not None and len(raw) > self.refuse_over:
                return 413, "Request Entity Too Large"
            self.puts.append((body.get("chunk"), raw))
            return 201, {}
        return 200, {}


def _hub(rec):
    h = hubmod.Hub("https://hub.example", "u", "tok", http=rec)
    h.server_url = "https://hub.example/user/u/"
    return h


@pytest.fixture
def small_pieces(monkeypatch):
    monkeypatch.setattr(hubmod, "CHUNK_BYTES", 8)
    monkeypatch.setattr(hubmod, "MIN_CHUNK_BYTES", 2)


def test_the_limits_are_5_gb():
    assert hubmod.TRANSFER_MB == 5 * 1024
    assert pj.UPLOAD_MB == hub_run.BACK_MB == hub_plugins.BACK_MB == hub_files.FETCH_MB == 5 * 1024
    assert hubmod.size_text(5 * 1024) == "5 GB" and hubmod.size_text(50) == "50 MB"


def test_a_file_that_fits_one_piece_is_one_plain_put(small_pieces):
    rec = Recorder()
    _hub(rec).put_file("a.txt", b"hello")
    assert rec.puts == [(None, b"hello")]


def test_an_empty_file_is_one_plain_put(small_pieces):
    rec = Recorder()
    _hub(rec).put_file("a.txt", b"")
    assert rec.puts == [(None, b"")]


def test_a_larger_file_goes_in_numbered_pieces_ending_with_minus_one(small_pieces, tmp_path):
    data = bytes(range(20))
    src = tmp_path / "big.bin"
    src.write_bytes(data)
    rec = Recorder()
    assert _hub(rec).put_path("big.bin", src) == 20
    assert [c for c, _ in rec.puts] == [1, 2, -1]
    assert b"".join(p for _, p in rec.puts) == data


def test_a_413_halves_the_piece_and_resends_it(small_pieces):
    data = bytes(range(20))
    rec = Recorder(refuse_over=4)
    _hub(rec).put_file("big.bin", data)
    assert all(len(p) <= 4 for _, p in rec.puts)
    assert rec.puts[0][0] == 1 and rec.puts[-1][0] == -1
    assert b"".join(p for _, p in rec.puts) == data


def test_a_hub_refusing_even_the_smallest_piece_says_so(small_pieces):
    with pytest.raises(hubmod.HubError, match="413"):
        _hub(Recorder(refuse_over=1)).put_file("big.bin", bytes(20))


def test_an_upload_that_ends_early_leaves_no_half_a_file(small_pieces):
    """Stop is heard between two pieces, and the hub keeps nothing under the file's name."""
    turn, rec, gone = turn_control.begin(None), Recorder(), []

    def transport(method, url, body):
        if method == "DELETE":
            gone.append(url)
            return 204, None
        got = rec(method, url, body)
        turn_control.request_cancel(turn.id, None)
        return got

    with turn_control.bound(turn), pytest.raises(turn_control.TurnCancelled):
        _hub(transport).put_file("work/big.bin", bytes(20))
    turn_control.end(turn)
    assert [c for c, _ in rec.puts] == [1] and gone == ["https://hub.example/user/u/api/contents/work/big.bin"]


def test_the_token_never_appears_in_a_413_error(small_pieces):
    h = hubmod.Hub("https://hub.example", "u", "tok-secret", http=Recorder(refuse_over=1))
    h.server_url = "https://hub.example/user/u/"
    with pytest.raises(hubmod.HubError) as exc:
        h.put_file("big.bin", bytes(20))
    assert "tok-secret" not in str(exc.value)
