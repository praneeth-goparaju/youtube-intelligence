"""Main entry point for the analyzer."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from shared.constants import ANALYSIS_TYPES

from .config import Config, config, validate_config
from .firebase_client import MAX_ANALYSIS_ATTEMPTS, initialize_firebase
from .gemini_client import test_connection
from .processors.batch import AnalysisStopped, BatchProcessor, run_all_analysis


def run_batch_mode(args) -> bool:
    """Run batch mode analysis (Gemini Batch API).

    Handles the 3-phase workflow: prepare -> submit -> poll -> import.
    With --loop, repeats until all videos are analyzed.

    Returns:
        False when a batch failed. Having nothing to do is no failure.
    """
    phase = args.phase
    analysis_type = args.type

    if phase == "status":
        _show_batch_status()
        return True

    from .batch_api.submit import save_unsaved_jobs

    try:
        save_unsaved_jobs()
    except Exception as e:
        print(f"  Could not save the record of a submitted batch job: {e}")
        return False

    if analysis_type == "all":
        succeeded = True
        for atype in ["thumbnail", "title_description"]:
            print(f"\n{'#' * 60}")
            print(f"  BATCH: {atype.upper()}")
            print(f"{'#' * 60}")
            succeeded = _run_batch_loop(phase, atype, args) and succeeded
        return succeeded
    return _run_batch_loop(phase, analysis_type, args)


def _run_batch_loop(phase: str, analysis_type: str, args) -> bool:
    """Run batch phases, looping if --loop is set. Returns False when a batch failed."""
    if not args.loop or phase != "all":
        result = _run_batch_phase(phase, analysis_type, args)
        return result is None or bool(result.get("success"))

    batch_num = 0
    total_processed = 0
    loop_args = argparse.Namespace(**vars(args))
    loop_args.videos = None

    while True:
        batch_num += 1
        print(f"\n{'=' * 60}")
        print(f"  BATCH JOB #{batch_num}  |  {total_processed:,} processed so far")
        print(f"{'=' * 60}")

        result = _run_batch_phase_with_stats(analysis_type, loop_args)

        if result is None:
            break

        if not result.get("success"):
            print(f"\n  Batch #{batch_num} failed. Stopping loop.")
            print(f"  Total imported before stopping: {total_processed + result.get('imported', 0):,}")
            return False

        imported = result.get("imported", 0)
        total_processed += imported
        loop_args.job_name = None
        print(f"\n  Batch #{batch_num} complete: {imported} imported  |  Running total: {total_processed:,}")

    print(f"\n{'=' * 60}")
    print("  ALL BATCHES COMPLETE")
    print(f"  Total batches: {batch_num - 1}")
    print(f"  Total imported: {total_processed:,}")
    print(f"{'=' * 60}")
    return True


def _import_succeeded(stats: dict) -> bool:
    """An import worked when it finished and saved something.

    Single unusable answers are normal (the safety filter blocks a thumbnail, an answer is cut off).
    A batch without one usable answer points to a fault that the next batch would have as well.
    """
    return not (stats.get("error") or stats.get("aborted") or stats.get("retryableFailures")) and (
        stats.get("imported", 0) > 0
    )


def _find_open_job(analysis_type: str) -> dict | None:
    """Find a job that is not finished, or whose results are not imported yet."""
    from .firebase_client import get_latest_batch_job, get_unimported_batch_job

    job = get_unimported_batch_job(analysis_type)
    for state in ("JOB_STATE_RUNNING", "JOB_STATE_PENDING", "JOB_STATE_QUEUED"):
        job = job or get_latest_batch_job(analysis_type, state=state)
    return job


def _run_batch_phase_with_stats(analysis_type: str, args) -> dict | None:
    """Run all batch phases and return stats. Returns None if no work to do.

    First checks for any succeeded-but-not-imported jobs and imports them
    before preparing new work (avoids duplicate submissions).
    """
    from .batch_api import (
        import_batch_results,
        poll_and_update,
        prepare_batch_requests,
        submit_batch,
    )
    from .batch_api.prepare import UnanalyzedVideos
    from .firebase_client import get_batch_job

    try:
        if args.job_name:
            job_record = get_batch_job(args.job_name.replace("/", "_"))
            if not job_record:
                raise ValueError(f"Batch job not found: {args.job_name}")
            if job_record["analysisType"] != analysis_type:
                raise ValueError(f"Batch job {args.job_name} is for {job_record['analysisType']}, not {analysis_type}")
        else:
            job_record = _find_open_job(analysis_type)

        if job_record:
            print(f"\n  Resuming batch job: {job_record['jobName']}")
        else:
            videos = getattr(args, "videos", None) or UnanalyzedVideos(analysis_type, args.channel, args.retry_failed)
            args.videos = videos
            jsonl_path, count = prepare_batch_requests(
                analysis_type=analysis_type, batch_size=args.batch_size, videos=videos
            )
            if count == 0:
                return None
            job_record = submit_batch(
                jsonl_path=jsonl_path,
                analysis_type=analysis_type,
                request_count=count,
            )

        job_name = job_record["jobName"]
        if job_record.get("state") != "JOB_STATE_SUCCEEDED":
            result = poll_and_update(
                analysis_type=analysis_type,
                poll_interval=args.poll_interval,
                job_name=job_name,
            )
            if not result or result.get("state") != "JOB_STATE_SUCCEEDED":
                return {"success": False}

        stats = import_batch_results(analysis_type=analysis_type, job_name=job_name)
        return {"success": _import_succeeded(stats), "imported": stats.get("imported", 0)}

    except Exception as e:
        print(f"  Batch processing failed: {e}")
        return {"success": False, "error": str(e)}


def _run_batch_phase(phase: str, analysis_type: str, args) -> dict | None:
    """Execute a specific batch phase for an analysis type.

    Returns:
        A dict with "success", or None when there was nothing to do.
    """
    if phase == "all":
        return _run_batch_phase_with_stats(analysis_type, args)
    try:
        return _run_single_phase(phase, analysis_type, args)
    except Exception as e:
        print(f"  Batch phase '{phase}' failed: {e}")
        return {"success": False, "error": str(e)}


def _run_single_phase(phase: str, analysis_type: str, args) -> dict | None:
    from .batch_api import (
        import_batch_results,
        poll_and_update,
        prepare_batch_requests,
        submit_batch,
    )

    if phase in ("prepare", "submit"):
        open_job = _find_open_job(analysis_type)
        if open_job:
            raise RuntimeError(
                f"{open_job['jobName']} ({open_job['state']}) is not finished or not imported yet, and its videos "
                "would be paid for twice. Run --phase poll and --phase import first."
            )

    if phase == "prepare":
        _path, count = prepare_batch_requests(
            analysis_type=analysis_type,
            channel_id=args.channel,
            batch_size=args.batch_size,
            retry_failed=args.retry_failed,
        )
        return {"success": True} if count else None

    if phase == "submit":
        import glob
        import os

        batch_dir = os.path.join(config.PROJECT_ROOT, "data", "batch")
        pattern = os.path.join(batch_dir, f"batch_{analysis_type}_*.jsonl")
        files = sorted(glob.glob(pattern), reverse=True)
        if not files:
            print(f"No prepared JSONL file found for {analysis_type}")
            return None
        jsonl_path = files[0]
        with open(jsonl_path) as f:
            count = sum(1 for _ in f)
        print(f"Using prepared file: {jsonl_path} ({count} requests)")

        job = submit_batch(
            jsonl_path=jsonl_path,
            analysis_type=analysis_type,
            request_count=count,
            job_name=args.job_name,
        )
        return {**job, "success": True}

    if phase == "poll":
        result = poll_and_update(
            analysis_type=analysis_type,
            poll_interval=args.poll_interval,
            job_name=args.job_name,
        )
        if not result:
            return None
        state = result.get("state", "")
        if state != "JOB_STATE_SUCCEEDED":
            print(f"Job did not succeed (state: {state}). Stopping.")
        return {**result, "success": state == "JOB_STATE_SUCCEEDED"}

    stats = import_batch_results(
        analysis_type=analysis_type,
        job_name=args.job_name,
    )
    if stats.get("nothingToDo"):
        return None
    return {**stats, "success": _import_succeeded(stats)}


def _show_batch_status():
    """Show status of all batch jobs."""
    from .batch_api.client import list_batch_jobs as list_api_jobs
    from .firebase_client import list_all_batch_jobs

    print("\n" + "=" * 70)
    print("  BATCH JOB STATUS")
    print("=" * 70)

    jobs = list_all_batch_jobs(limit=20)
    if not jobs:
        print("\n  No batch jobs found in Firestore.")
    else:
        print(f"\n  {'Job Name':<35} {'Type':<20} {'State':<25} {'Requests':<10} {'Imported'}")
        print(f"  {'-' * 35} {'-' * 20} {'-' * 25} {'-' * 10} {'-' * 8}")
        for job in jobs:
            name = job.get("jobName", job.get("id", "?"))
            if len(name) > 33:
                name = "..." + name[-30:]
            atype = job.get("analysisType", "?")
            state = job.get("state", "?")
            count = job.get("requestCount", "?")
            imported = "Yes" if job.get("importedAt") else "Failed" if job.get("importFailed") else "No"
            print(f"  {name:<35} {atype:<20} {state:<25} {str(count):<10} {imported}")

    print("\n  Checking Gemini API for active jobs...")
    try:
        api_jobs = list_api_jobs(limit=10)
        from .batch_api.client import _state_str

        active = [
            j
            for j in api_jobs
            if _state_str(j.state) not in {"JOB_STATE_SUCCEEDED", "JOB_STATE_FAILED", "JOB_STATE_CANCELLED"}
        ]
        if active:
            print(f"\n  {len(active)} active job(s) in Gemini API:")
            for j in active:
                print(f"    {j.name}: {j.state}")
        else:
            print("  No active jobs in Gemini API.")
    except Exception as e:
        print(f"  Could not check API: {e}")

    print()


def _get_type_description(analysis_type: str) -> str:
    """Get a human-readable description for an analysis type."""
    if analysis_type == "thumbnail":
        return "thumbnail (vision, ~109 Gemini fields)"
    elif analysis_type == "title_description":
        return "title_description (hybrid: 75 Gemini + 59 local fields)"
    else:
        return "all (thumbnail + title_description)"


def _print_config_summary(args):
    """Print a structured config summary after validation."""
    from .firebase_client import get_all_channels, get_all_channels_unfiltered

    print("\n" + "-" * 60)

    if args.mode == "batch":
        print("  Mode:            BATCH (50% cost savings)")
    else:
        print("  Mode:            SYNC (per-video API calls)")

    print(f"  Analysis type:   {_get_type_description(args.type)}")

    if args.channel:
        print(f"  Channel filter:  {args.channel}")
    else:
        try:
            enabled = get_all_channels()
            total = get_all_channels_unfiltered()
            print(f"  Channels:        {len(enabled)} enabled / {len(total)} total")
        except Exception:
            print("  Channels:        All channels")

    print(f"  Gemini model:    {config.GEMINI_MODEL}")

    if args.mode == "batch":
        print(f"  Batch size:      {args.batch_size:,} max requests/job")
        phases = args.phase.upper()
        if phases == "ALL":
            phases = "PREPARE -> SUBMIT -> POLL -> IMPORT"
        print(f"\n  Phase: {phases}")

    print("-" * 60)


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(description="YouTube Intelligence System - AI Analysis")
    parser.add_argument(
        "--type",
        "-t",
        choices=["all", "thumbnail", "title_description"],
        default="all",
        help="Type of analysis to run (thumbnail=vision, title_description=combined text)",
    )
    parser.add_argument("--limit", "-l", type=int, default=None, help="Limit videos per channel")
    parser.add_argument("--channel", "-c", type=str, default=None, help="Process only this channel ID")
    parser.add_argument("--validate", action="store_true", help="Only validate configuration and connections")

    parser.add_argument(
        "--mode",
        "-m",
        choices=["sync", "batch"],
        default="sync",
        help="Processing mode: sync (default, per-video) or batch (Gemini Batch API, 50%% cost savings)",
    )
    parser.add_argument(
        "--phase",
        choices=["all", "prepare", "submit", "poll", "import", "status"],
        default="all",
        help="Batch phase to run (default: all phases sequentially)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=25,
        help="Maximum requests per batch job (default: 25; Tier 1 allows about 680, use 50000 for Tier 2+)",
    )
    parser.add_argument(
        "--poll-interval", type=int, default=None, help="Seconds between poll checks (default: from config/60s)"
    )
    parser.add_argument("--job-name", type=str, default=None, help="Specific batch job name to poll/import")
    parser.add_argument(
        "--loop", action="store_true", help="Loop batch jobs until all videos are analyzed (batch mode only)"
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help=f"Include videos whose analysis failed {MAX_ANALYSIS_ATTEMPTS} times; they are left out otherwise",
    )

    args = parser.parse_args()

    if args.limit is not None and args.mode == "batch":
        parser.error("--limit works only in sync mode. Use --batch-size for the size of a batch job.")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1")

    if args.channel:
        if not args.channel.startswith("UC") or len(args.channel) != 24:
            print(f"\nError: Invalid channel ID format: {args.channel}")
            print("Channel IDs should start with 'UC' and be 24 characters long.")
            print("Example: UCxxxxxxxxxxxxxxxxxxxxxxx")
            sys.exit(1)

    print("\n" + "=" * 60)
    print("  YouTube Intelligence System - Phase 2: AI Analysis")
    print("=" * 60 + "\n")

    print("Validating configuration...")
    if not validate_config():
        print("\nConfiguration validation failed. Please check your .env file.")
        sys.exit(1)
    Config.load()
    print("Configuration OK")

    print("Initializing Firebase...")
    initialize_firebase()
    print("Firebase connected")

    if args.mode == "batch" and args.phase == "status":
        _show_batch_status()
        return

    if not (args.mode == "batch" and args.phase == "import"):
        print("Testing Gemini API connection...")
        if not test_connection():
            print("\nGemini API connection failed. Please check your GOOGLE_API_KEY.")
            sys.exit(1)
        print(f"Gemini API connected (model: {config.GEMINI_MODEL})")

    if args.validate:
        print("\nValidation complete. All connections OK!")
        sys.exit(0)

    _print_config_summary(args)

    if args.mode == "batch":
        succeeded = run_batch_mode(args)
    else:
        try:
            succeeded = _run_sync_mode(args)
        except AnalysisStopped as e:
            print(f"\n{e}")
            succeeded = False

    if not succeeded:
        print("\n" + "=" * 60)
        print("  Analysis FAILED. See the messages above.")
        print("=" * 60 + "\n")
        sys.exit(1)

    print("\n" + "=" * 60)
    print("  Analysis Complete!")
    print("=" * 60 + "\n")


def _run_sync_mode(args) -> bool:
    """Analyze video by video. Returns False when an analysis type had failures and not one success."""
    if args.channel:
        results = []
        for analysis_type in ANALYSIS_TYPES if args.type == "all" else [args.type]:
            print(f"\nProcessing {analysis_type} analysis for channel {args.channel}...")
            processor = BatchProcessor(analysis_type, retry_failed=args.retry_failed)
            stats = processor.process_channel(args.channel, limit=args.limit)
            print(f"Completed: {stats['successful']} successful, {stats['failed']} failed")
            results.append(stats)
    elif args.type == "all":
        results = run_all_analysis(limit_per_channel=args.limit, retry_failed=args.retry_failed).values()
    else:
        processor = BatchProcessor(args.type, retry_failed=args.retry_failed)
        results = [processor.process_all_channels(limit=args.limit)]

    return all(stats["successful"] or not stats["failed"] for stats in results)


if __name__ == "__main__":
    main()
