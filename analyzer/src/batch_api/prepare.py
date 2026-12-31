"""Prepare JSONL request files for Gemini Batch API.

Collects unanalyzed videos from Firestore and builds JSONL files
with the proper request format for thumbnail and title_description analysis.
"""

import glob
import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from shared.constants import (
    ANALYSIS_TYPE_THUMBNAIL,
    ANALYSIS_TYPE_TITLE_DESCRIPTION,
    GEMINI_MODEL,
)

from ..config import config, logger
from ..firebase_client import (
    download_thumbnail,
    get_all_channels,
    get_channel,
    iter_unanalyzed_videos,
)
from ..prompts import (
    THUMBNAIL_SYSTEM_INSTRUCTION,
    THUMBNAIL_USER_PROMPT,
    TITLE_DESC_SYSTEM_INSTRUCTION,
    TITLE_DESC_USER_PROMPT,
    build_title_description_input,
)
from .schemas import ThumbnailAnalysisSchema, TitleDescriptionAnalysisSchema


def _build_thumbnail_request(channel_id: str, video_id: str, image_bytes: bytes) -> dict[str, Any]:
    """Build a single thumbnail batch request.

    Embeds the image as inline base64 data. GCS URIs don't work because the
    Gemini API service account lacks read access to the Firebase Storage bucket.
    """
    import base64

    b64_data = base64.b64encode(image_bytes).decode("ascii")

    return {
        "key": f"{channel_id}_{video_id}_{ANALYSIS_TYPE_THUMBNAIL}",
        "request": {
            "model": f"models/{GEMINI_MODEL}",
            "contents": [
                {
                    "parts": [
                        {"text": THUMBNAIL_USER_PROMPT},
                        {
                            "inline_data": {
                                "data": b64_data,
                                "mime_type": "image/jpeg",
                            }
                        },
                    ]
                }
            ],
            "system_instruction": {"parts": [{"text": THUMBNAIL_SYSTEM_INSTRUCTION}]},
            "generation_config": {
                "response_mime_type": "application/json",
                "response_json_schema": _pydantic_to_schema(ThumbnailAnalysisSchema),
                "temperature": 0.1,
                "max_output_tokens": 16384,
            },
        },
    }


def _build_title_description_request(channel_id: str, video_id: str, title: str, description: str) -> dict[str, Any]:
    """Build a single title+description batch request."""
    input_text = build_title_description_input(title, description)
    user_prompt = f"{TITLE_DESC_USER_PROMPT}\n\nText to analyze:\n{input_text}"

    return {
        "key": f"{channel_id}_{video_id}_{ANALYSIS_TYPE_TITLE_DESCRIPTION}",
        "request": {
            "model": f"models/{GEMINI_MODEL}",
            "contents": [{"parts": [{"text": user_prompt}]}],
            "system_instruction": {"parts": [{"text": TITLE_DESC_SYSTEM_INSTRUCTION}]},
            "generation_config": {
                "response_mime_type": "application/json",
                "response_json_schema": _pydantic_to_schema(TitleDescriptionAnalysisSchema),
                "temperature": 0.1,
                "max_output_tokens": 16384,
            },
        },
    }


def _pydantic_to_schema(model_class) -> dict[str, Any]:
    """Convert a Pydantic model to JSON Schema dict for the Batch API.

    The Batch API JSONL format requires a raw JSON Schema dict (not a Pydantic
    model object) since it's serialized to JSON. Pydantic generates $defs/$ref
    for nested models, but the Gemini Batch API doesn't support those — we must
    inline all references.
    """
    schema = model_class.model_json_schema()
    defs = schema.pop("$defs", {})
    if defs:
        schema = _resolve_refs(schema, defs)
    return schema


def _resolve_refs(node: Any, defs: dict[str, Any]) -> Any:
    """Recursively resolve all $ref pointers by inlining from $defs."""
    if isinstance(node, dict):
        if "$ref" in node:
            ref_path = node["$ref"]
            ref_name = ref_path.split("/")[-1]
            resolved = defs.get(ref_name, {})
            return _resolve_refs(resolved, defs)
        return {k: _resolve_refs(v, defs) for k, v in node.items()}
    if isinstance(node, list):
        return [_resolve_refs(item, defs) for item in node]
    return node


class UnanalyzedVideos:
    """The videos that still need an analysis, over all channels.

    One instance keeps its place between batches, so a run with many small batches reads every video once.
    """

    def __init__(self, analysis_type: str, channel_id: str | None = None, retry_failed: bool = False):
        if channel_id:
            channel = get_channel(channel_id)
            if not channel:
                raise ValueError(f"Channel not found: {channel_id}")
            self._channels = [channel]
        else:
            self._channels = get_all_channels()
        self.analysis_type = analysis_type
        self.total_channels = len(self._channels)
        self.channels_started = 0
        self._videos = self._iterate(retry_failed)

    def _iterate(self, retry_failed: bool) -> Iterator[tuple[str, dict[str, Any]]]:
        for channel in self._channels:
            channel_id = channel["id"]
            self.channels_started += 1
            name = channel.get("title", channel.get("name", channel_id))
            print(f"  [{self.channels_started}/{self.total_channels}] {name[:35]}")
            for video in iter_unanalyzed_videos(channel_id, self.analysis_type, retry_failed=retry_failed):
                yield channel_id, video

    def __iter__(self) -> Iterator[tuple[str, dict[str, Any]]]:
        return self._videos


def prepare_batch_requests(
    analysis_type: str,
    channel_id: str | None = None,
    batch_size: int = 50000,
    videos: UnanalyzedVideos | None = None,
    retry_failed: bool = False,
) -> tuple[str, int]:
    """Prepare a JSONL file with batch requests for unanalyzed videos.

    Args:
        analysis_type: 'thumbnail' or 'title_description'.
        channel_id: Optional single channel ID. If None, processes all channels.
        batch_size: Maximum requests per JSONL file.
        videos: Where to continue. If None, starts with the first channel.
        retry_failed: Include videos whose analysis failed too often.

    Returns:
        Tuple of (jsonl_file_path, request_count).
    """
    if analysis_type not in (ANALYSIS_TYPE_THUMBNAIL, ANALYSIS_TYPE_TITLE_DESCRIPTION):
        raise ValueError(f"Unknown analysis type: {analysis_type}")

    print(f"\nPreparing {analysis_type} batch requests (batch size: {batch_size})...\n")
    if videos is None:
        videos = UnanalyzedVideos(analysis_type, channel_id, retry_failed)

    timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    output_dir = os.path.join(config.PROJECT_ROOT, "data", "batch")
    os.makedirs(output_dir, exist_ok=True)
    jsonl_path = os.path.join(output_dir, f"batch_{analysis_type}_{timestamp}.jsonl")
    unfinished_path = f"{jsonl_path}.unfinished"

    request_count = 0
    missing_data = 0

    # The submit phase only looks for *.jsonl, so an interrupted run leaves nothing it could submit.
    with open(unfinished_path, "w") as f:
        if batch_size > 0:
            for ch_id, video in videos:
                request = _build_request(analysis_type, ch_id, video["id"], video)
                if request is None:
                    missing_data += 1
                    continue

                f.write(json.dumps(request) + "\n")
                request_count += 1
                if request_count >= batch_size:
                    break

    print("\n  Batch preparation complete:")
    print(
        f"    Requests written:  {request_count}" + (" (hit batch size limit)" if request_count >= batch_size else "")
    )
    print(f"    Missing data:      {missing_data}")
    print(f"    Channels scanned:  {videos.channels_started}/{videos.total_channels}")

    if request_count == 0:
        os.remove(unfinished_path)
        print("  No requests to process — all videos already analyzed.")
        return "", 0

    # An earlier file that was never submitted has the same videos, and submitting it later would pay for them again.
    for old_path in glob.glob(os.path.join(output_dir, f"batch_{analysis_type}_*.jsonl")):
        os.remove(old_path)
        print(f"    Removed old file:  {old_path}")
    os.replace(unfinished_path, jsonl_path)
    print(f"    Output file:       {jsonl_path}")
    return jsonl_path, request_count


def _build_request(analysis_type: str, channel_id: str, video_id: str, video: dict[str, Any]) -> dict[str, Any] | None:
    """Build a single batch request based on analysis type."""
    if analysis_type == ANALYSIS_TYPE_THUMBNAIL:
        thumbnail_path = video.get("thumbnailStoragePath", "")
        if not thumbnail_path:
            return None
        try:
            image_bytes = download_thumbnail(thumbnail_path)
        except Exception as e:
            logger.warning(f"Failed to download thumbnail {thumbnail_path}: {e}")
            return None
        return _build_thumbnail_request(channel_id, video_id, image_bytes)

    elif analysis_type == ANALYSIS_TYPE_TITLE_DESCRIPTION:
        title = video.get("title", "")
        if not title or not title.strip():
            return None
        description = video.get("description", "")
        return _build_title_description_request(channel_id, video_id, title, description)

    return None
