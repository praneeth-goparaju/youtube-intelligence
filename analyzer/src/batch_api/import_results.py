"""Import results from completed Gemini Batch API jobs.

Downloads output JSONL, parses each result line, and saves analysis
data to the appropriate Firestore subcollection.
"""

import json
import os
import re
from datetime import UTC, datetime
from typing import Any

from google.genai import errors

from ..analyzers.local_text_features import deep_merge, extract_local_features
from ..config import config, logger
from ..firebase_client import (
    get_all_channels_unfiltered,
    get_unimported_batch_job,
    get_video_texts,
    record_analysis_failure,
    save_analysis,
    update_batch_job,
)
from ..firebase_client import (
    get_batch_job as get_batch_job_record,
)

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
from ..analysis_metadata import normalize_allowed_values, stamp_analysis_metadata
from .client import (
    _state_str,
    access_refused_reason,
    download_result_file,
)
from .client import (
    get_batch_job as get_batch_job_status,
)


class InvalidBatchResult(ValueError):
    """A result row cannot be imported, regardless of whether processing is retried."""

    def __init__(self, message: str, *, invalid_key: bool = False, api_error: bool = False):
        super().__init__(message)
        self.invalid_key = invalid_key
        self.api_error = api_error


def import_batch_results(
    analysis_type: str,
    job_name: str | None = None,
) -> dict[str, Any]:
    """Import results from a completed batch job into Firestore.

    Finds the oldest succeeded-but-not-imported job for the analysis type,
    or uses the provided job_name. Downloads the result file and processes
    each line into Firestore.

    Args:
        analysis_type: The analysis type ('thumbnail' or 'title_description').
        job_name: Specific job name to import from (optional).

    Returns:
        Import statistics dict.
    """
    if job_name:
        job_id = job_name.replace("/", "_") if "/" in job_name else job_name
        job_record = get_batch_job_record(job_id)
        if not job_record:
            print(f"Batch job not found in Firestore: {job_name}")
            return {"error": "Job not found"}
    else:
        job_record = get_unimported_batch_job(analysis_type)
        if not job_record:
            print(f"No completed batch job found to import for {analysis_type}")
            return {"nothingToDo": True}
        job_id = job_record["id"]

    if job_record.get("analysisType", analysis_type) != analysis_type:
        print(f"Batch job {job_record['jobName']} is for {job_record['analysisType']}, not for {analysis_type}")
        return {"error": f"Job is for {job_record['analysisType']}"}

    batch_job_name = job_record["jobName"]
    request_count = job_record.get("requestCount", "?")
    print(f"\nImporting results from batch job: {batch_job_name}")
    print(
        f"  Analysis type: {analysis_type}"
        + (" (hybrid: Gemini + local features)" if analysis_type == "title_description" else "")
    )
    print(f"  Expected results: {request_count}")

    try:
        job = get_batch_job_status(batch_job_name)
    except errors.ClientError as error:
        refused = access_refused_reason(error)
        if refused:
            update_batch_job(job_id, {"error": refused})
            raise RuntimeError(refused) from error
        return _give_up_if_gone(job_id, error)

    if _state_str(job.state) != "JOB_STATE_SUCCEEDED":
        print(f"  Job state is {job.state}, cannot import results")
        return {"error": f"Job not in succeeded state: {job.state}"}

    try:
        output_path = _download_results(job, job_record, analysis_type)
    except errors.ClientError as error:
        return _give_up_if_gone(job_id, error)
    if not output_path:
        return {"error": "Could not download results"}

    print("  Loading channel list for validation...")
    all_channels = get_all_channels_unfiltered()
    valid_channel_ids = frozenset(ch["id"] for ch in all_channels)
    print(f"  Validating against {len(valid_channel_ids)} known channels")

    stats = _process_result_file(output_path, analysis_type, valid_channel_ids)

    unusable_videos = stats.pop("unusableVideos")
    final_reason = None
    if isinstance(request_count, int) and stats["total"] != request_count and not stats["aborted"]:
        stats["aborted"] = True
        stats["abortReason"] = f"Expected {request_count} results, received {stats['total']}"
        if (job_record.get("importStats") or {}).get("abortReason") == stats["abortReason"]:
            final_reason = stats["abortReason"]
    elif stats["total"] and stats["invalidKeys"] == stats["total"]:
        final_reason = "None of the results belongs to a known channel"

    if stats.get("aborted"):
        print(f"\n  IMPORT ABORTED: {stats.get('abortReason', 'Unknown reason')}")

    complete = not stats["aborted"] and not stats["retryableFailures"] and not final_reason
    if complete or final_reason:
        for channel_id, video_id in unusable_videos:
            record_analysis_failure(channel_id, video_id, analysis_type)
    update_batch_job(
        job_id,
        {
            "importedAt": datetime.now(UTC).replace(tzinfo=None).isoformat() if complete else None,
            "importStats": stats,
            "error": None,
            **({"importFailed": final_reason} if final_reason else {}),
        },
    )
    if final_reason:
        stats["error"] = final_reason
        _print_given_up(final_reason)

    print("\n  Import complete:" if complete else "\n  Import incomplete:")
    print(f"    Total results:       {stats['total']}")
    print(f"    Successful imports:  {stats['imported']}")
    print(f"    Failed imports:      {stats['failed']}")
    print(f"    Parse errors:        {stats['parseErrors']}")
    if stats.get("invalidKeys", 0) > 0:
        print(f"    Invalid keys:        {stats['invalidKeys']}")
    if stats.get("localFeaturesMerged", 0) > 0:
        print(f"    Local features:      {stats['localFeaturesMerged']} merged (title_description)")

    return stats


def _give_up_if_gone(job_id: str, error: errors.ClientError) -> dict[str, Any]:
    """Close a job whose results Gemini no longer has, so that its videos can be prepared again.

    The Files API answers 403 as well as 404 for a file that has expired. Every other error is passed on.
    """
    if error.code not in (403, 404):
        raise error
    reason = f"Gemini no longer has the results ({error.code})"
    update_batch_job(job_id, {"importFailed": reason})
    _print_given_up(reason)
    return {"error": reason}


def _print_given_up(reason: str) -> None:
    print(f"\n  THE JOB CANNOT BE IMPORTED: {reason}")
    print("  The next run prepares its missing videos again. To try this job once more, name it with --job-name.")


def _download_results(job, job_record: dict[str, Any], analysis_type: str) -> str | None:
    """Download result file from a completed batch job."""
    output_dir = os.path.join(config.PROJECT_ROOT, "data", "batch", "results")
    os.makedirs(output_dir, exist_ok=True)

    timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    output_path = os.path.join(output_dir, f"results_{analysis_type}_{timestamp}.jsonl")

    # Try dest.file_name (Gemini Developer API)
    if job.dest and hasattr(job.dest, "file_name") and job.dest.file_name:
        print(f"  Downloading from file: {job.dest.file_name}")
        download_result_file(job.dest.file_name, output_path)
        return output_path

    # Try dest.gcs_uri (Vertex AI)
    if job.dest and hasattr(job.dest, "gcs_uri") and job.dest.gcs_uri:
        print(f"  Result at GCS: {job.dest.gcs_uri}")
        logger.warning("GCS URI download not implemented — use gsutil manually")
        return None

    if job.dest and hasattr(job.dest, "inlined_responses") and job.dest.inlined_responses:
        print("  Processing inlined responses...")
        with open(output_path, "w") as f:
            for resp in job.dest.inlined_responses:
                f.write(json.dumps(_serialize_response(resp)) + "\n")
        return output_path

    dest_file = job_record.get("destFileName")
    if dest_file:
        print(f"  Downloading from tracked file: {dest_file}")
        download_result_file(dest_file, output_path)
        return output_path

    logger.error("Could not determine result location for batch job")
    return None


def _serialize_response(resp) -> dict[str, Any]:
    """Serialize a batch response object to dict."""
    if isinstance(resp, dict):
        return resp
    if hasattr(resp, "to_dict"):
        return resp.to_dict()
    return {"raw": str(resp)}


def _process_result_file(
    file_path: str,
    analysis_type: str,
    valid_channel_ids: frozenset[str],
    failure_threshold: float = 0.2,
) -> dict[str, Any]:
    """Process a JSONL result file and import each result to Firestore.

    Each line in the JSONL is expected to have:
    - key: "{channelId}_{videoId}_{analysisType}"
    - response: The Gemini API response object

    Returns:
        Statistics dict.
    """
    stats = {
        "total": 0,
        "imported": 0,
        "failed": 0,
        "retryableFailures": 0,
        "parseErrors": 0,
        "invalidKeys": 0,
        "localFeaturesMerged": 0,
        "aborted": False,
        "unusableVideos": [],
    }

    with open(file_path) as f:
        lines = [line for line in f if line.strip()]
    total_lines = len(lines)
    videos_by_channel = _videos_by_channel(lines, analysis_type) if analysis_type == "title_description" else {}

    current_channel = None
    video_text_cache: dict[str, dict[str, str]] = {}
    cached_channel: str | None = None

    for line_num, line in enumerate(lines, 1):
        stats["total"] += 1

        try:
            result = json.loads(line.strip())
        except json.JSONDecodeError as e:
            logger.error(f"JSON parse error on line {line_num}: {e}")
            stats["parseErrors"] += 1
            continue

        if not isinstance(result, dict):
            logger.error(f"Expected a result object on line {line_num}")
            stats["parseErrors"] += 1
            continue

        key = result.get("key", "")
        try:
            if isinstance(key, str) and len(key) >= 24 and key[:24] in valid_channel_ids:
                ch_id = key[:24]
                current_channel = ch_id
                if analysis_type == "title_description" and ch_id != cached_channel:
                    video_text_cache = get_video_texts(ch_id, videos_by_channel.get(ch_id, []))
                    cached_channel = ch_id

            merged_local = _import_single_result(result, analysis_type, valid_channel_ids, video_text_cache)
            stats["imported"] += 1
            if merged_local:
                stats["localFeaturesMerged"] += 1
        except InvalidBatchResult as e:
            logger.error(f"Invalid result on line {line_num}: {e}")
            stats["failed"] += 1
            if e.invalid_key:
                stats["invalidKeys"] += 1
            elif not e.api_error:
                stats["unusableVideos"].append(_parse_result_key(key, analysis_type))
        except Exception as e:
            logger.error(f"Import error on line {line_num}: {e}")
            stats["failed"] += 1
            stats["retryableFailures"] += 1

        if stats["total"] >= 10:
            failure_rate = stats["retryableFailures"] / stats["total"]
            if failure_rate > failure_threshold:
                logger.error(
                    f"Failure rate {failure_rate:.1%} exceeds threshold "
                    f"{failure_threshold:.0%} after {stats['total']} results. Aborting."
                )
                stats["aborted"] = True
                stats["abortReason"] = f"Failure rate {failure_rate:.1%} exceeded {failure_threshold:.0%} threshold"
                break

        if stats["total"] % 100 == 0:
            ch_display = current_channel or "?"
            print(
                f"  [{stats['total']:>{len(str(total_lines))}}/{total_lines}]  {ch_display} — "
                f"{stats['imported']} imported, {stats['failed']} failed"
            )

    return stats


def _videos_by_channel(lines: list[str], analysis_type: str) -> dict[str, list[str]]:
    """List the videos in a result file per channel, to read only their texts."""
    videos: dict[str, list[str]] = {}
    for line in lines:
        try:
            result = json.loads(line)
        except json.JSONDecodeError:
            continue
        channel_id, video_id = _parse_result_key(
            result.get("key", "") if isinstance(result, dict) else "", analysis_type
        )
        if channel_id:
            videos.setdefault(channel_id, []).append(video_id)
    return videos


def _import_single_result(
    result: dict[str, Any],
    analysis_type: str,
    valid_channel_ids: frozenset[str],
    video_text_cache: dict[str, dict[str, str]],
) -> bool:
    """Import a single batch result into Firestore.

    Parses the key to extract channelId and videoId, validates them,
    then extracts the JSON response text and saves it as analysis data.

    Returns:
        True if local features were merged, False otherwise.
    """
    key = result.get("key", "")
    response = result.get("response", {})

    channel_id, video_id = _parse_result_key(key, analysis_type)

    if not channel_id or not video_id:
        logger.debug(f"Unparseable key: {key}")
        raise InvalidBatchResult("Could not parse result key", invalid_key=True)

    if channel_id not in valid_channel_ids:
        logger.warning(f"Unknown channel ID in batch result: {channel_id}")
        raise InvalidBatchResult("Unknown channel ID in batch result", invalid_key=True)

    # A request that Gemini calls invalid (HTTP 400, or 3 as a gRPC code) stays invalid, so it counts as unusable.
    error = result.get("error")
    if error and not (isinstance(error, dict) and error.get("code") in (400, 3)):
        raise InvalidBatchResult(f"Gemini could not process the request: {error}", api_error=True)

    analysis_data = _extract_analysis_data(response)

    if not analysis_data:
        logger.debug(f"Empty response for key: {key}")
        raise InvalidBatchResult("No analysis data in response")

    merged_local = False
    if analysis_type == "title_description":
        video_texts = video_text_cache.get(video_id)
        if video_texts:
            local_features = extract_local_features(video_texts["title"], video_texts["description"])
            analysis_data = deep_merge(analysis_data, local_features)
            merged_local = True

    normalize_allowed_values(analysis_data, analysis_type)
    stamp_analysis_metadata(analysis_data)
    analysis_data["batchMode"] = True

    save_analysis(channel_id, video_id, analysis_type, analysis_data)
    return merged_local


def _parse_result_key(key: str, analysis_type: str) -> tuple[str, str]:
    """Parse a batch result key into channel_id and video_id.

    Key format: "{channelId}_{videoId}_{analysisType}"
    Channel IDs: 24 chars starting with UC
    Video IDs: 11 chars
    """
    suffix = f"_{analysis_type}"
    if not isinstance(key, str) or not key.endswith(suffix):
        return "", ""
    key = key[: -len(suffix)]

    if len(key) >= 36 and key[0:2] == "UC" and key[24] == "_":
        channel_id = key[:24]
        video_id = key[25:]
        if not _VIDEO_ID_RE.match(video_id):
            logger.warning(f"Invalid video ID format in batch key: {video_id}")
            return "", ""
        return channel_id, video_id

    logger.warning(f"Batch key does not match expected format: {key[:40]}")
    return "", ""


def _extract_analysis_data(response: dict[str, Any]) -> dict[str, Any] | None:
    """Extract analysis JSON from a Gemini batch response.

    The response structure from the batch API contains candidates
    with content parts. The text part contains our JSON analysis.
    """
    if not isinstance(response, dict):
        return None
    candidates = response.get("candidates", [])
    if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], dict):
        return None

    candidate = candidates[0]
    content = candidate.get("content", {})
    if not isinstance(content, dict):
        return None
    parts = content.get("parts", [])

    if not isinstance(parts, list) or not parts or not isinstance(parts[0], dict):
        return None

    text = parts[0].get("text", "")
    if not isinstance(text, str) or not text:
        return None

    from shared.gemini_utils import extract_json_from_response

    try:
        clean = extract_json_from_response(text)
        analysis = json.loads(clean)
        return analysis if isinstance(analysis, dict) else None
    except json.JSONDecodeError:
        return None
