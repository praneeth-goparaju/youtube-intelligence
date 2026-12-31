"""Submit batch jobs and track them in Firestore.

Handles uploading JSONL files, creating batch jobs, and recording
job metadata in the batch_jobs Firestore collection.
"""

import glob
import json
import os
import random
import re
import time
from datetime import UTC, datetime
from typing import Any

from google.genai import errors

from shared.constants import BATCH_ANALYSIS_VERSION, GEMINI_MODEL

from ..config import config, logger
from ..firebase_client import get_latest_batch_job, save_batch_job, update_batch_job
from .client import (
    COMPLETED_STATES,
    _state_str,
    access_refused_reason,
    create_batch_job,
    poll_batch_job,
    upload_jsonl_file,
)

SAVE_ATTEMPTS = 3
UNSAVED_JOB_SUFFIX = ".unsaved-job.json"


def submit_batch(
    jsonl_path: str,
    analysis_type: str,
    request_count: int,
    job_name: str | None = None,
) -> dict[str, Any]:
    """Submit a JSONL file as a batch prediction job.

    Args:
        jsonl_path: Path to the prepared JSONL file.
        analysis_type: The analysis type ('thumbnail' or 'title_description').
        request_count: Number of requests in the JSONL file.
        job_name: Optional display name for the job.

    Returns:
        Dict with job info including 'jobName' and 'state'.
    """
    if not jsonl_path:
        raise ValueError("No JSONL file path provided")

    if job_name and not re.match(r"^[A-Za-z0-9_-]{1,128}$", job_name):
        raise ValueError("Invalid job name. Use alphanumeric, dash, underscore only (max 128 chars).")

    if job_name:
        display_name = job_name
    else:
        timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        nonce = random.randint(1000, 9999)
        display_name = f"batch_{analysis_type}_{timestamp}_{nonce}"

    print("\nSubmitting batch job...")
    print(f"  File: {jsonl_path}")
    print(f"  Requests: {request_count}")
    print(f"  Model: {GEMINI_MODEL}")

    print("  Uploading JSONL file...")
    file_name = upload_jsonl_file(jsonl_path, display_name)
    print(f"  Uploaded as: {file_name}")

    print("  Creating batch job...")
    job = create_batch_job(GEMINI_MODEL, file_name)
    print(f"  Job created: {job.name}")
    print(f"  State: {job.state}")

    # Renamed at once, so that a second `--phase submit` cannot pay for the same requests again.
    if os.path.exists(jsonl_path):
        os.replace(jsonl_path, f"{jsonl_path}.submitted")
        jsonl_path = f"{jsonl_path}.submitted"

    job_record = {
        "jobName": job.name,
        "displayName": display_name,
        "analysisType": analysis_type,
        "model": GEMINI_MODEL,
        "analysisVersion": BATCH_ANALYSIS_VERSION,
        "state": _state_str(job.state),
        "requestCount": request_count,
        "srcFileName": file_name,
        "jsonlPath": jsonl_path,
        "createdAt": datetime.now(UTC).replace(tzinfo=None).isoformat(),
        "completedAt": None,
        "importedAt": None,
        "importStats": None,
    }
    _save_new_job(job_record)

    if analysis_type == "thumbnail":
        cost_per_req = 0.002
    else:
        cost_per_req = 0.001
    est_cost = request_count * cost_per_req
    print(f"  Estimated cost: ~${est_cost:.2f} ({request_count} requests x ~${cost_per_req}/req at batch pricing)")

    return job_record


def _save_new_job(job_record: dict[str, Any]) -> None:
    """Save the record of a paid job. Without it the next run would pay for the same videos again."""
    job_name = job_record["jobName"]
    job_id = job_name.replace("/", "_")
    for attempt in range(1, SAVE_ATTEMPTS + 1):
        try:
            save_batch_job(job_id, job_record)
            print(f"  Tracked in Firestore: batch_jobs/{job_id}")
            return
        except Exception as e:
            logger.warning(f"Could not save batch job {job_name} (attempt {attempt}/{SAVE_ATTEMPTS}): {e}")
            if attempt == SAVE_ATTEMPTS:
                path = job_record["jsonlPath"] + UNSAVED_JOB_SUFFIX
                print(f"  JOB {job_name} IS SUBMITTED, BUT FIRESTORE HAS NO RECORD OF IT.")
                with open(path, "w") as f:
                    json.dump(job_record, f)
                print(f"  The next batch run saves the record from {path}")
                raise
            time.sleep(attempt * 2)


def save_unsaved_jobs() -> None:
    """Save the job records that an earlier run could only write to a file."""
    for path in glob.glob(os.path.join(config.PROJECT_ROOT, "data", "batch", f"*{UNSAVED_JOB_SUFFIX}")):
        with open(path) as f:
            job_record = json.load(f)
        _save_new_job(job_record)
        os.remove(path)


def poll_and_update(
    analysis_type: str,
    poll_interval: int | None = None,
    job_name: str | None = None,
) -> dict[str, Any]:
    """Poll a batch job until completion and update Firestore.

    Finds the latest active job for the analysis type, or uses the
    provided job_name. Polls until a terminal state is reached.

    Args:
        analysis_type: The analysis type to find jobs for.
        poll_interval: Seconds between polls (default: config value).
        job_name: Specific job name to poll (optional).

    Returns:
        Updated job record dict.
    """
    interval = poll_interval or config.BATCH_POLL_INTERVAL

    if job_name:
        batch_job_name = job_name
        job_id = job_name.replace("/", "_") if "/" in job_name else job_name
    else:
        job_record = _find_active_job(analysis_type)
        if not job_record:
            print(f"No active batch job found for {analysis_type}")
            return {}
        batch_job_name = job_record["jobName"]
        job_id = job_record["id"]

    print(f"\nPolling batch job: {batch_job_name}")
    print(f"  Analysis type: {analysis_type}")
    print(f"  Poll interval: {interval}s")

    try:
        job = poll_batch_job(batch_job_name, poll_interval=interval)
    except errors.ClientError as error:
        refused = access_refused_reason(error)
        if refused:
            update_batch_job(job_id, {"error": refused})
            raise RuntimeError(refused) from error
        if error.code != 404:
            raise
        updates = {"state": "JOB_STATE_FAILED", "error": "Gemini no longer has the job (404)"}
        update_batch_job(job_id, updates)
        print(f"\nJob closed: {updates['error']}. The next run prepares its videos again.")
        return {**updates, "jobName": batch_job_name, "jobId": job_id}

    state = _state_str(job.state)
    updates = {"state": state, "error": str(job.error) if getattr(job, "error", None) else None}
    if state == "JOB_STATE_SUCCEEDED":
        updates["completedAt"] = datetime.now(UTC).replace(tzinfo=None).isoformat()
        if job.dest:
            if hasattr(job.dest, "file_name") and job.dest.file_name:
                updates["destFileName"] = job.dest.file_name
            if hasattr(job.dest, "gcs_uri") and job.dest.gcs_uri:
                updates["destGcsUri"] = job.dest.gcs_uri
            if hasattr(job.dest, "inlined_responses") and job.dest.inlined_responses:
                updates["hasInlinedResponses"] = True
    if hasattr(job, "completion_stats") and job.completion_stats:
        stats = job.completion_stats
        updates["completionStats"] = {
            "successCount": getattr(stats, "success_count", 0),
            "failureCount": getattr(stats, "failure_count", 0),
        }

    update_batch_job(job_id, updates)

    print(f"\nJob completed: {state}")
    if "completionStats" in updates:
        cs = updates["completionStats"]
        print(f"  Success: {cs['successCount']}, Failures: {cs['failureCount']}")

    return {**updates, "jobName": batch_job_name, "jobId": job_id}


def _find_active_job(analysis_type: str) -> dict[str, Any] | None:
    """Find the latest non-terminal batch job for an analysis type."""
    for state in ("JOB_STATE_RUNNING", "JOB_STATE_PENDING", "JOB_STATE_QUEUED"):
        job = get_latest_batch_job(analysis_type, state=state)
        if job:
            return job

    job = get_latest_batch_job(analysis_type)
    if job and job.get("state") not in COMPLETED_STATES:
        return job

    return None
