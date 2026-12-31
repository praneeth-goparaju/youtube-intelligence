"""Firebase client for accessing Firestore and Storage."""

from collections.abc import Iterator
from itertools import islice
from typing import Any

import firebase_admin
from firebase_admin import firestore, storage
from google.cloud.firestore_v1 import FieldFilter

from shared.constants import COLLECTION_BATCH_JOBS
from shared.firebase_utils import get_firebase_credentials

from .config import config

MAX_ANALYSIS_ATTEMPTS = 3

_ANALYSIS_INPUT_FIELDS = [
    "title",
    "description",
    "isShort",
    "thumbnailStoragePath",
    "thumbnails",
    "analysisFailures",
]

_app: firebase_admin.App | None = None
_db: firestore.Client | None = None
_bucket = None


def initialize_firebase() -> None:
    """Initialize Firebase Admin SDK."""
    global _app, _db, _bucket

    if _app is not None:
        return

    cred = get_firebase_credentials(config)

    _app = firebase_admin.initialize_app(cred, {"storageBucket": config.FIREBASE_STORAGE_BUCKET})

    _db = firestore.client()
    _bucket = storage.bucket()


def get_db() -> firestore.Client:
    """Get Firestore client."""
    if _db is None:
        initialize_firebase()
    return _db


def get_bucket():
    """Get Storage bucket."""
    if _bucket is None:
        initialize_firebase()
    return _bucket


def get_all_channels() -> list[dict[str, Any]]:
    """Get channels with analyzeEnabled == True from Firestore.

    Channels without the analyzeEnabled field are excluded.
    Use get_all_channels_unfiltered() for status displays.
    """
    db = get_db()
    query = db.collection("channels").where(filter=FieldFilter("analyzeEnabled", "==", True))
    return [{"id": doc.id, **doc.to_dict()} for doc in query.stream()]


def get_all_channels_unfiltered() -> list[dict[str, Any]]:
    """Get all channels from Firestore (no analyzeEnabled filter)."""
    db = get_db()
    docs = db.collection("channels").stream()
    return [{"id": doc.id, **doc.to_dict()} for doc in docs]


def get_channel(channel_id: str) -> dict[str, Any] | None:
    """Get a single channel by ID."""
    db = get_db()
    doc = db.collection("channels").document(channel_id).get()
    if doc.exists:
        return {"id": doc.id, **doc.to_dict()}
    return None


def iter_unanalyzed_videos(
    channel_id: str,
    analysis_type: str,
    page_size: int = 300,
    retry_failed: bool = False,
) -> Iterator[dict[str, Any]]:
    """Yield the videos of a channel that still need an analysis, reading each video only once.

    Shorts are left out, and so are videos whose analysis failed MAX_ANALYSIS_ATTEMPTS times
    (a thumbnail the safety filter always blocks, for example), unless retry_failed is set.
    Keep the iterator to continue where the last batch ended.

    Args:
        channel_id: The channel ID to fetch videos for.
        analysis_type: The analysis type to check (thumbnail, title_description).
        page_size: Number of videos to fetch per Firestore query page.
        retry_failed: Also yield videos that failed too often.
    """
    db = get_db()
    videos_ref = db.collection("channels").document(channel_id).collection("videos")
    last_doc = None

    while True:
        query = videos_ref.order_by("__name__").select(_ANALYSIS_INPUT_FIELDS).limit(page_size)
        if last_doc is not None:
            query = query.start_after(last_doc)

        docs = list(query.stream())
        candidates = {}
        for video_doc in docs:
            video = video_doc.to_dict()
            failures = (video.get("analysisFailures") or {}).get(analysis_type, 0)
            if not video.get("isShort", False) and (retry_failed or failures < MAX_ANALYSIS_ATTEMPTS):
                candidates[video_doc.id] = video

        if candidates:
            refs = [videos_ref.document(vid).collection("analysis").document(analysis_type) for vid in candidates]
            for snapshot in db.get_all(refs, field_paths=[]):
                if snapshot.exists:
                    del candidates[snapshot.reference.parent.parent.id]
            for video_id, video in candidates.items():
                yield {"id": video_id, **video}

        if len(docs) < page_size:
            return
        last_doc = docs[-1]


def get_unanalyzed_videos_paginated(
    channel_id: str, analysis_type: str, limit: int = 100, page_size: int = 300, retry_failed: bool = False
) -> list[dict[str, Any]]:
    """Get at most `limit` videos of a channel that still need an analysis."""
    return list(islice(iter_unanalyzed_videos(channel_id, analysis_type, page_size, retry_failed), limit))


def record_analysis_failure(channel_id: str, video_id: str, analysis_type: str) -> None:
    """Count an unusable answer on the video, so that it is left out after MAX_ANALYSIS_ATTEMPTS."""
    video_ref = get_db().collection("channels").document(channel_id).collection("videos").document(video_id)
    video_ref.set({"analysisFailures": {analysis_type: firestore.Increment(1)}}, merge=True)


def get_video(channel_id: str, video_id: str) -> dict[str, Any] | None:
    """Fetch a single video document."""
    db = get_db()
    doc = db.collection("channels").document(channel_id).collection("videos").document(video_id).get()
    if doc.exists:
        return doc.to_dict()
    return None


def get_video_texts(channel_id: str, video_ids: list[str]) -> dict[str, dict[str, str]]:
    """Fetch title and description for the given videos of a channel.

    Returns a dict keyed by video_id with {title, description} values.
    Used by batch import to avoid N+1 individual video fetches.
    """
    db = get_db()
    videos_ref = db.collection("channels").document(channel_id).collection("videos")
    result = {}
    for start in range(0, len(video_ids), 300):
        refs = [videos_ref.document(video_id) for video_id in video_ids[start : start + 300]]
        for doc in db.get_all(refs, field_paths=["title", "description"]):
            if doc.exists:
                data = doc.to_dict()
                result[doc.id] = {"title": data.get("title", ""), "description": data.get("description", "")}
    return result


def save_analysis(channel_id: str, video_id: str, analysis_type: str, data: dict[str, Any]) -> None:
    """Save analysis results for a video."""
    db = get_db()
    (
        db.collection("channels")
        .document(channel_id)
        .collection("videos")
        .document(video_id)
        .collection("analysis")
        .document(analysis_type)
        .set(data, merge=True)
    )


def has_analysis(channel_id: str, video_id: str, analysis_type: str) -> bool:
    """Check if analysis exists for a video."""
    db = get_db()
    doc = (
        db.collection("channels")
        .document(channel_id)
        .collection("videos")
        .document(video_id)
        .collection("analysis")
        .document(analysis_type)
        .get()
    )
    return doc.exists


def download_thumbnail(storage_path: str) -> bytes:
    """Download thumbnail from storage as bytes."""
    bucket = get_bucket()
    blob = bucket.blob(storage_path)
    return blob.download_as_bytes()


def save_analysis_progress(analysis_type: str, data: dict[str, Any]) -> None:
    """Save analysis progress."""
    db = get_db()
    db.collection("analysis_progress").document(analysis_type).set(data, merge=True)


def get_analysis_progress(analysis_type: str) -> dict[str, Any] | None:
    """Get analysis progress."""
    db = get_db()
    doc = db.collection("analysis_progress").document(analysis_type).get()
    if doc.exists:
        return doc.to_dict()
    return None


def save_batch_job(job_id: str, data: dict[str, Any]) -> None:
    """Save or update a batch job record."""
    db = get_db()
    db.collection(COLLECTION_BATCH_JOBS).document(job_id).set(data, merge=True)


def get_batch_job(job_id: str) -> dict[str, Any] | None:
    """Get a batch job record by ID."""
    db = get_db()
    doc = db.collection(COLLECTION_BATCH_JOBS).document(job_id).get()
    if doc.exists:
        return {"id": doc.id, **doc.to_dict()}
    return None


def get_batch_jobs_by_state(state: str, analysis_type: str | None = None) -> list[dict[str, Any]]:
    """Get batch jobs filtered by state and optionally analysis type."""
    db = get_db()
    query = db.collection(COLLECTION_BATCH_JOBS).where(filter=FieldFilter("state", "==", state))
    if analysis_type:
        query = query.where(filter=FieldFilter("analysisType", "==", analysis_type))
    query = query.order_by("createdAt", direction=firestore.Query.DESCENDING)
    docs = query.stream()
    return [{"id": doc.id, **doc.to_dict()} for doc in docs]


def get_latest_batch_job(analysis_type: str, state: str | None = None) -> dict[str, Any] | None:
    """Get the most recent batch job for an analysis type."""
    db = get_db()
    query = db.collection(COLLECTION_BATCH_JOBS).where(filter=FieldFilter("analysisType", "==", analysis_type))
    if state:
        query = query.where(filter=FieldFilter("state", "==", state))
    query = query.order_by("createdAt", direction=firestore.Query.DESCENDING).limit(1)
    docs = list(query.stream())
    if docs:
        return {"id": docs[0].id, **docs[0].to_dict()}
    return None


def get_unimported_batch_job(analysis_type: str) -> dict[str, Any] | None:
    """Find the oldest succeeded job with unfinished result processing.

    A job with importFailed is left out: its results are gone, and its videos are prepared again.
    """
    jobs = get_batch_jobs_by_state("JOB_STATE_SUCCEEDED", analysis_type)
    return next((job for job in reversed(jobs) if not job.get("importedAt") and not job.get("importFailed")), None)


def list_all_batch_jobs(limit: int = 20) -> list[dict[str, Any]]:
    """List recent batch jobs."""
    db = get_db()
    query = (
        db.collection(COLLECTION_BATCH_JOBS).order_by("createdAt", direction=firestore.Query.DESCENDING).limit(limit)
    )
    docs = query.stream()
    return [{"id": doc.id, **doc.to_dict()} for doc in docs]


def update_batch_job(job_id: str, updates: dict[str, Any]) -> None:
    """Update specific fields on a batch job record."""
    db = get_db()
    db.collection(COLLECTION_BATCH_JOBS).document(job_id).update(updates)
