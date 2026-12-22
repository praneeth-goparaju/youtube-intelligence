"""Firestore still holds legacy `title` analyses; insights must use them when title_description is missing."""

from insights.src import firebase_client


def test_legacy_title_analysis_is_used_when_title_description_is_missing(monkeypatch):
    monkeypatch.setattr(firebase_client, "get_all_channels", lambda: [{"id": "UCchannel", "title": "Channel"}])
    monkeypatch.setattr(
        firebase_client, "get_channel_videos", lambda _id: [{"id": "new"}, {"id": "old"}, {"id": "none"}]
    )
    analyses = {
        "new": {"title_description": {"source": "current"}, "title": {"source": "legacy"}},
        "old": {"title": {"source": "legacy"}, "thumbnail": {"layout": "x"}},
        "none": {"thumbnail": {"layout": "x"}},
    }
    monkeypatch.setattr(firebase_client, "_batch_get_analyses_for_channel", lambda *_args: analyses)

    videos = {v["video_id"]: v for v in firebase_client.get_all_videos_with_analyses()}

    assert videos["new"]["title_analysis"] == {"source": "current"}
    assert videos["old"]["title_analysis"] == {"source": "legacy"}
    assert "none" not in videos
