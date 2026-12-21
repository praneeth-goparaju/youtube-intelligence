"""Hidden probe for task min_videos. Copied into the candidate tree only at grading time."""

import sys

import pytest

from insights.src import main as insights_main


def _videos(content_type, count):
    return [
        {
            "videoId": f"{content_type[:3]}{i:08d}",
            "channel": {"subscriberCount": 50_000},
            "video": {
                "publishedAt": "2025-06-01T10:00:00Z",
                "calculated": {"viewsPerSubscriber": 0.1 * (i + 1), "publishDayOfWeek": "Monday", "publishHourIST": 18},
            },
            "thumbnail_analysis": {"composition": {"layoutType": "centered"}},
            "title_analysis": {
                "contentSignals": {"contentType": content_type, "isRecipe": content_type == "recipe"},
                "hooks": {"powerWords": "easy"},
                "keywords": {"niche": "cooking", "primaryKeyword": "biryani"},
            },
        }
        for i in range(count)
    ]


@pytest.fixture
def run(monkeypatch, tmp_path):
    saved, files = {}, {}
    monkeypatch.setattr(insights_main, "initialize_firebase", lambda: None)
    monkeypatch.setattr(
        insights_main,
        "get_all_videos_with_analyses",
        lambda channel_id=None: _videos("recipe", 40) + _videos("vlog", 12),
    )
    monkeypatch.setattr(insights_main, "save_insights", lambda name, data: saved.__setitem__(name, data))
    monkeypatch.setattr(insights_main, "save_to_file", lambda name, data: files.__setitem__(name, data))
    for attr in ("save_bridge_documents",):
        monkeypatch.setattr(insights_main, attr, lambda *a, **k: None)

    def _run(*argv):
        saved.clear()
        files.clear()
        monkeypatch.setattr(sys, "argv", ["insights", "--dry-run", "--type", "profiles", *argv])
        insights_main.main()
        return files

    return _run


def test_flag_lowers_threshold(run):
    files = run("--min-videos", "10")
    assert "recipe" in files and "vlog" in files


def test_flag_raises_threshold(run):
    files = run("--min-videos", "41")
    assert "recipe" not in files and "vlog" not in files


def test_default_threshold_unchanged(run):
    files = run()
    assert "recipe" in files and "vlog" not in files


def test_summary_records_threshold(run):
    assert run("--min-videos", "10")["summary"]["minVideosPerType"] == 10
    assert run()["summary"]["minVideosPerType"] == 30


def test_rejects_non_positive(run):
    run("--min-videos", "10")
    with pytest.raises(SystemExit):
        run("--min-videos", "0")
