"""Thumbnail analysis using Gemini Vision."""

from typing import Any

import requests

from ..analysis_metadata import normalize_allowed_values, stamp_analysis_metadata
from ..firebase_client import download_thumbnail, has_analysis, save_analysis
from ..gemini_client import GeminiResponseError, analyze_image


class ThumbnailAnalyzer:
    """Analyzer for YouTube video thumbnails."""

    ANALYSIS_TYPE = "thumbnail"

    def analyze(
        self, channel_id: str, video_id: str, thumbnail_path: str, force: bool = False
    ) -> dict[str, Any] | None:
        """
        Analyze a video thumbnail.

        Args:
            channel_id: The channel ID
            video_id: The video ID
            thumbnail_path: Path to thumbnail in Firebase Storage
            force: Force re-analysis even if already exists

        Returns:
            Analysis results, or None when the video is already analyzed or has no thumbnail path.
            Operational failures are raised to the caller.
        """
        if not force and has_analysis(channel_id, video_id, self.ANALYSIS_TYPE):
            return None

        if not thumbnail_path:
            return None

        image_data = download_thumbnail(thumbnail_path)

        result = analyze_image(
            None,
            image_data,
            analysis_type=self.ANALYSIS_TYPE,
        )

        if not result:
            raise GeminiResponseError(f"Empty result from Gemini for thumbnail {video_id}")

        normalize_allowed_values(result, self.ANALYSIS_TYPE)
        stamp_analysis_metadata(result)

        save_analysis(channel_id, video_id, self.ANALYSIS_TYPE, result)

        return result

    def analyze_from_url(
        self, channel_id: str, video_id: str, thumbnail_url: str, force: bool = False
    ) -> dict[str, Any] | None:
        """
        Analyze a thumbnail from URL (for testing without storage).

        Args:
            channel_id: The channel ID
            video_id: The video ID
            thumbnail_url: URL to the thumbnail image
            force: Force re-analysis even if already exists

        Returns:
            Analysis results, or None when the video is already analyzed.
            Operational failures are raised to the caller.
        """
        if not force and has_analysis(channel_id, video_id, self.ANALYSIS_TYPE):
            return None

        response = requests.get(thumbnail_url, timeout=30)
        response.raise_for_status()
        image_data = response.content

        result = analyze_image(
            None,
            image_data,
            analysis_type=self.ANALYSIS_TYPE,
        )

        if not result:
            raise GeminiResponseError(f"Empty result from Gemini for thumbnail URL {video_id}")

        normalize_allowed_values(result, self.ANALYSIS_TYPE)
        stamp_analysis_metadata(result)

        save_analysis(channel_id, video_id, self.ANALYSIS_TYPE, result)

        return result
