"""A connection that goes silent must end in an error, against a real local server that never answers."""

import socket

import httpx
import pytest

from analyzer.src import gemini_client
from analyzer.src.batch_api import client as batch_client


@pytest.fixture
def silent_server(monkeypatch):
    with socket.create_server(("127.0.0.1", 0)) as server:
        monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", f"http://127.0.0.1:{server.getsockname()[1]}")
        for module in (gemini_client, batch_client):
            monkeypatch.setattr(module, "_client", None)
            monkeypatch.setattr(module, "REQUEST_TIMEOUT_MS", 200)
        monkeypatch.setattr(batch_client, "FILE_TIMEOUT_MS", 200)
        monkeypatch.setattr(gemini_client.config, "GOOGLE_API_KEY", "test-api-key")
        monkeypatch.setattr(gemini_client.time, "sleep", lambda _seconds: None)
        yield


def test_an_analysis_ends_when_gemini_is_silent(silent_server):
    with pytest.raises(gemini_client.GeminiAPIError, match="Timeout"):
        gemini_client.analyze_text(None, "Title: Biryani", analysis_type="title_description")


def test_batch_calls_end_when_gemini_is_silent(silent_server, tmp_path):
    requests = tmp_path / "requests.jsonl"
    requests.write_text("{}\n")
    for call in (
        lambda: batch_client.get_batch_job("batches/1"),
        lambda: batch_client.upload_jsonl_file(str(requests), "requests"),
        lambda: batch_client.download_result_file("files/1", str(tmp_path / "results.jsonl")),
    ):
        with pytest.raises(httpx.TimeoutException):
            call()


def test_files_get_more_time_than_questions():
    assert batch_client.FILE_TIMEOUT_MS > batch_client.REQUEST_TIMEOUT_MS >= 60_000
