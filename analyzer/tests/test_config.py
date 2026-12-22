"""Tests for analyzer Config loading of analyzer-specific fields."""

from analyzer.src.config import Config


def _fresh_load():
    """Force a reload under the current (mocked) environment."""
    Config._loaded = False
    Config.load()


class TestAnalyzerConfigLoad:
    def test_load_sets_analyzer_specific_fields(self):
        _fresh_load()
        assert Config.GCS_BUCKET_URI == "gs://test-bucket.appspot.com"
        assert Config.GEMINI_MODEL  # populated from the shared constant
        assert Config.BATCH_POLL_INTERVAL == 60

    def test_private_key_newlines_are_normalized(self, monkeypatch):
        monkeypatch.setenv("FIREBASE_PRIVATE_KEY", "line1\\nline2")
        _fresh_load()
        assert Config.FIREBASE_PRIVATE_KEY == "line1\nline2"
