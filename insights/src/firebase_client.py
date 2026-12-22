"""Firebase client for insights module."""

import logging
from typing import Any

import firebase_admin
from firebase_admin import firestore

from shared.allowed_values import normalize_analysis
from shared.constants import ANALYSIS_TYPE_THUMBNAIL, ANALYSIS_TYPE_TITLE_DESCRIPTION
from shared.firebase_utils import get_firebase_credentials

from .config import config

logger = logging.getLogger(__name__)

# Legacy fallback type for channels analyzed before title_description was introduced
_LEGACY_TITLE_TYPE = "title"


_app: firebase_admin.App | None = None
_db: firestore.Client | None = None


def initialize_firebase() -> None:
    """Initialize Firebase Admin SDK."""
    global _app, _db

    if _app is not None:
        return

    config.initialize()

    try:
        cred = get_firebase_credentials(config)

        _app = firebase_admin.initialize_app(cred, {"storageBucket": config.FIREBASE_STORAGE_BUCKET})

        _db = firestore.client()
    except ValueError:
        # Firebase already initialized in another module
        _app = firebase_admin.get_app()
        _db = firestore.client()
    except Exception as e:
        logger.error(f"Error initializing Firebase: {e}")
        raise RuntimeError(f"Failed to initialize Firebase: {e}") from e


def get_db() -> firestore.Client:
    """Get Firestore client."""
    if _db is None:
        initialize_firebase()
    return _db


def get_all_channels() -> list[dict[str, Any]]:
    """Get all channels.

    Returns:
        List of channel documents with 'id' field.

    Raises:
        RuntimeError: If fetching channels fails.
    """
    try:
        db = get_db()
        docs = db.collection("channels").stream()
        return [{"id": doc.id, **doc.to_dict()} for doc in docs]
    except Exception as e:
        raise RuntimeError(f"Failed to fetch channels from Firestore: {e}") from e


def get_channel_videos(channel_id: str) -> list[dict[str, Any]]:
    """Get all videos for a channel.

    Args:
        channel_id: The channel ID to fetch videos for.

    Returns:
        List of video documents with 'id' field.

    Raises:
        RuntimeError: If fetching videos fails.
    """
    try:
        db = get_db()
        docs = db.collection("channels").document(channel_id).collection("videos").stream()
        return [{"id": doc.id, **doc.to_dict()} for doc in docs]
    except Exception as e:
        raise RuntimeError(f"Failed to fetch videos for channel {channel_id}: {e}") from e


def _batch_get_analyses_for_channel(
    channel_id: str,
    video_ids: list[str],
    analysis_types: list[str],
    batch_size: int = 500,
) -> dict[str, dict[str, Any]]:
    """Batch-fetch analysis documents for a channel's videos.

    Args:
        channel_id: The channel ID.
        video_ids: List of video IDs to fetch analyses for.
        analysis_types: List of analysis types to fetch (e.g. ['title_description', 'title', 'thumbnail']).
        batch_size: Max documents per get_all() call (Firestore limit).

    Returns:
        Dict mapping video_id -> {analysis_type: data}.
    """
    db = get_db()
    channel_ref = db.collection("channels").document(channel_id)

    # Build all document references
    refs = []
    for video_id in video_ids:
        video_ref = channel_ref.collection("videos").document(video_id)
        for atype in analysis_types:
            refs.append(video_ref.collection("analysis").document(atype))

    # Fetch in batches
    results: dict[str, dict[str, Any]] = {}
    for i in range(0, len(refs), batch_size):
        batch_refs = refs[i : i + batch_size]
        snapshots = db.get_all(batch_refs)

        for snapshot in snapshots:
            if not snapshot.exists:
                continue
            # Path: channels/{channelId}/videos/{videoId}/analysis/{type}
            a_type = snapshot.reference.id
            vid_id = snapshot.reference.parent.parent.id

            if vid_id not in results:
                results[vid_id] = {}
            results[vid_id][a_type] = snapshot.to_dict()

    return results


def get_all_videos_with_analyses(channel_id: str | None = None) -> list[dict[str, Any]]:
    """Load videos with both thumbnail and title analyses.

    Uses batch reads (db.get_all) instead of per-video document fetches
    for dramatically fewer Firestore reads.

    Returns videos that have at least a title analysis (needed for content type).
    Thumbnail analysis is included when available but not required.

    Args:
        channel_id: If provided, only load videos from this channel.

    Returns:
        List of video dicts with channel, video, title_analysis, and
        thumbnail_analysis (may be None).
    """
    if channel_id:
        db = get_db()
        doc = db.collection("channels").document(channel_id).get()
        if not doc.exists:
            print(f"  Channel {channel_id} not found in Firestore")
            return []
        channels = [{"id": doc.id, **doc.to_dict()}]
    else:
        channels = get_all_channels()
    print(f"  Found {len(channels)} channel{'s' if len(channels) != 1 else ''}")

    all_videos = []
    skipped_no_videos = 0
    skipped_no_analysis = 0

    for i, channel in enumerate(channels, 1):
        channel_id = channel["id"]
        channel_name = channel.get("title", channel_id)
        print(f"  [{i}/{len(channels)}] {channel_name}...", end=" ", flush=True)

        videos = get_channel_videos(channel_id)

        if not videos:
            print("no videos")
            skipped_no_videos += 1
            continue

        video_ids = [v["id"] for v in videos]
        video_map = {v["id"]: v for v in videos}

        # Batch fetch all analyses (include legacy 'title' as fallback)
        analyses = _batch_get_analyses_for_channel(
            channel_id, video_ids, [ANALYSIS_TYPE_TITLE_DESCRIPTION, _LEGACY_TITLE_TYPE, ANALYSIS_TYPE_THUMBNAIL]
        )

        channel_count = 0
        for video_id in video_ids:
            video_analyses = analyses.get(video_id, {})

            # Title/description analysis (required — provides content type)
            title_analysis = video_analyses.get(ANALYSIS_TYPE_TITLE_DESCRIPTION)
            if not title_analysis:
                title_analysis = video_analyses.get(_LEGACY_TITLE_TYPE)

            if not title_analysis:
                skipped_no_analysis += 1
                continue  # Skip videos without title analysis

            thumbnail_analysis = video_analyses.get(ANALYSIS_TYPE_THUMBNAIL)

            # Older analyses were written before the allowed values reached Gemini: map unlisted answers
            # to "other" so each field keeps a small, comparable set of categories.
            normalize_analysis(title_analysis, ANALYSIS_TYPE_TITLE_DESCRIPTION, map_unknown=True)
            if thumbnail_analysis:
                normalize_analysis(thumbnail_analysis, ANALYSIS_TYPE_THUMBNAIL, map_unknown=True)

            all_videos.append(
                {
                    "channel_id": channel_id,
                    "video_id": video_id,
                    "channel": channel,
                    "video": video_map[video_id],
                    "title_analysis": title_analysis,
                    "thumbnail_analysis": thumbnail_analysis,
                }
            )
            channel_count += 1

        print(f"{channel_count}/{len(videos)} analyzed")

    if skipped_no_videos:
        print(f"  Skipped {skipped_no_videos} channels with no videos")
    if skipped_no_analysis:
        print(f"  Skipped {skipped_no_analysis} videos with no analysis")

    return all_videos


def save_insights(insight_type: str, data: dict[str, Any]) -> None:
    """Save insights to Firestore."""
    try:
        db = get_db()
        db.collection("insights").document(insight_type).set(data)
    except Exception as e:
        logger.error(f"Error saving insights for {insight_type}: {e}")
        raise


def get_saved_profiles_and_gaps() -> tuple[dict, dict | None]:
    """Read previously generated profiles and gap data for a bridge-only run."""
    profiles = {}
    gaps = None
    for snapshot in get_db().collection("insights").stream():
        data = snapshot.to_dict()
        if snapshot.id == "contentGaps":
            gaps = data
        elif isinstance(data.get("contentType"), str) and data.get("summary", {}).get("totalVideos", 0) > 0:
            profiles[snapshot.id] = data
    return profiles, gaps
