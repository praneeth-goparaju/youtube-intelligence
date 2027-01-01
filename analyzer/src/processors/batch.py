"""Batch processing for analysis jobs."""

import os
import time
from collections.abc import Callable
from typing import Any

from tqdm import tqdm

from shared.constants import ANALYSIS_TYPES

from ..analyzers import ThumbnailAnalyzer, TitleDescriptionAnalyzer
from ..config import config, logger
from ..firebase_client import get_all_channels, get_unanalyzed_videos_paginated, record_analysis_failure
from ..gemini_client import GeminiAccessError, GeminiAPIError, GeminiRateLimitError, GeminiResponseError
from .progress import ProgressTracker

DEFAULT_VIDEO_LIMIT = int(os.environ.get("DEFAULT_VIDEO_LIMIT", "10000"))
MAX_REFUSALS_IN_A_ROW = 5


class AnalysisStopped(Exception):
    """The quota is used up or the API key is refused, so the remaining videos would fail as well."""


class BatchProcessor:
    """Process videos in batches for analysis."""

    def __init__(self, analysis_type: str, retry_failed: bool = False):
        """
        Initialize batch processor.

        Args:
            analysis_type: Type of analysis (thumbnail, title_description)
            retry_failed: Include videos whose analysis failed too often
        """
        self.analysis_type = analysis_type
        self.retry_failed = retry_failed
        self.progress = ProgressTracker(analysis_type)
        self.refusals_in_a_row = 0

        analyzers = {
            "thumbnail": ThumbnailAnalyzer(),
            "title_description": TitleDescriptionAnalyzer(),
        }

        if analysis_type not in analyzers:
            raise ValueError(f"Unknown analysis type: {analysis_type}")

        self.analyzer = analyzers[analysis_type]

    def process_all_channels(
        self, limit: int | None = None, channel_filter: Callable[[dict], bool] | None = None
    ) -> dict[str, Any]:
        """
        Process all channels.

        Args:
            limit: Maximum number of videos to process per channel (None = all)
            channel_filter: Optional filter function for channels

        Returns:
            Processing statistics
        """
        channels = get_all_channels()

        if channel_filter:
            channels = [c for c in channels if channel_filter(c)]

        print(f"\n{'=' * 60}")
        print(f"  {self.analysis_type.upper()} ANALYSIS")
        print(f"  Processing {len(channels)} channels")
        print(f"{'=' * 60}\n")

        total_processed = 0
        total_successful = 0
        total_failed = 0
        total_skipped = 0

        for channel in channels:
            channel_id = channel["id"]
            channel_title = channel.get("channelTitle", channel_id)

            print(f"\nChannel: {channel_title}")
            print("-" * 40)

            stats = self.process_channel(channel_id, limit=limit)

            total_processed += stats["processed"]
            total_successful += stats["successful"]
            total_failed += stats["failed"]
            total_skipped += stats["skipped"]

        return {
            "channels": len(channels),
            "processed": total_processed,
            "successful": total_successful,
            "failed": total_failed,
            "skipped": total_skipped,
        }

    def process_channel(self, channel_id: str, limit: int | None = None) -> dict[str, Any]:
        """
        Process all videos in a channel.

        Uses paginated fetching to avoid loading all videos into memory at once.

        Args:
            channel_id: The channel ID to process
            limit: Maximum number of videos to process (None = all)

        Returns:
            Processing statistics

        Raises:
            AnalysisStopped: After several quota or API key errors in a row, also over more than one channel
        """
        effective_limit = limit or DEFAULT_VIDEO_LIMIT
        videos = get_unanalyzed_videos_paginated(
            channel_id, self.analysis_type, effective_limit, retry_failed=self.retry_failed
        )

        if not videos:
            print("  No unanalyzed videos found")
            return {"processed": 0, "successful": 0, "failed": 0, "skipped": 0}

        self.progress.start(len(videos))

        for video in tqdm(videos, desc=f"  Analyzing {self.analysis_type}s"):
            video_id = video["id"]
            refusal = None

            try:
                result = self._analyze_video(channel_id, video)

                if result is None:
                    self.progress.record_skip()
                else:
                    self.progress.record_success()

            except GeminiRateLimitError as e:
                logger.warning(f"Rate limit hit for {video_id}: {e}")
                self.progress.record_failure()
                refusal = e
                time.sleep(config.REQUEST_DELAY * 4)

            except GeminiAccessError as e:
                logger.error(f"Access refused for {video_id}: {e}")
                self.progress.record_failure()
                refusal = e

            except GeminiResponseError as e:
                logger.error(f"Invalid Gemini response for {video_id}: {e}")
                self.progress.record_failure()
                record_analysis_failure(channel_id, video_id, self.analysis_type)

            except GeminiAPIError as e:
                logger.error(f"Gemini API error for {video_id}: {e}")
                self.progress.record_failure()

            except (ConnectionError, TimeoutError, OSError) as e:
                logger.error(f"Network error processing {video_id}: {type(e).__name__}: {e}")
                self.progress.record_failure()

            except Exception as e:
                logger.error(f"Unexpected error processing {video_id}: {type(e).__name__}: {e}")
                self.progress.record_failure()

            self.refusals_in_a_row = self.refusals_in_a_row + 1 if refusal else 0
            if self.refusals_in_a_row == MAX_REFUSALS_IN_A_ROW:
                self.progress.force_save()
                raise AnalysisStopped(
                    f"Stopped after {MAX_REFUSALS_IN_A_ROW} quota or API key errors in a row. The last one: {refusal}"
                )

            time.sleep(config.REQUEST_DELAY)

        self.progress.force_save()
        stats = self.progress.get_stats()
        print(f"  Completed: {stats['successful']} success, {stats['failed']} failed, {stats['skipped']} skipped")

        return {
            "processed": stats["processed"],
            "successful": stats["successful"],
            "failed": stats["failed"],
            "skipped": stats["skipped"],
        }

    def _analyze_video(self, channel_id: str, video: dict[str, Any]) -> dict[str, Any] | None:
        """
        Analyze a single video.

        Args:
            channel_id: The channel ID
            video: Video data dictionary

        Returns:
            Analysis result or None if skipped/failed
        """
        video_id = video["id"]

        if self.analysis_type == "thumbnail":
            thumbnail_path = video.get("thumbnailStoragePath", "")
            if not thumbnail_path:
                thumbnails = video.get("thumbnails", {})
                thumbnail_url = thumbnails.get("medium", thumbnails.get("default", ""))
                if thumbnail_url:
                    return self.analyzer.analyze_from_url(channel_id, video_id, thumbnail_url)
                return None
            return self.analyzer.analyze(channel_id, video_id, thumbnail_path)

        elif self.analysis_type == "title_description":
            title = video.get("title", "")
            description = video.get("description", "")
            return self.analyzer.analyze(channel_id, video_id, title, description)

        return None


def run_all_analysis(limit_per_channel: int | None = None, retry_failed: bool = False) -> dict[str, Any]:
    """
    Run all analysis types on all channels.

    Args:
        limit_per_channel: Maximum videos per channel per analysis type
        retry_failed: Include videos whose analysis failed too often

    Returns:
        Combined statistics
    """
    results = {}

    for analysis_type in ANALYSIS_TYPES:
        print(f"\n\n{'#' * 60}")
        print(f"  STARTING {analysis_type.upper()} ANALYSIS")
        print(f"{'#' * 60}")

        processor = BatchProcessor(analysis_type, retry_failed)
        results[analysis_type] = processor.process_all_channels(limit=limit_per_channel)

    print(f"\n\n{'=' * 60}")
    print("  ANALYSIS COMPLETE - SUMMARY")
    print(f"{'=' * 60}")

    for analysis_type, stats in results.items():
        print(f"\n{analysis_type.upper()}:")
        print(f"  Channels: {stats['channels']}")
        print(f"  Processed: {stats['processed']}")
        print(f"  Successful: {stats['successful']}")
        print(f"  Failed: {stats['failed']}")
        print(f"  Skipped: {stats['skipped']}")

    return results
