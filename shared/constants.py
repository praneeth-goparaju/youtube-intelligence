"""Shared constants for YouTube Intelligence System.

This module provides centralized constants used across all phases
to ensure consistency in collection names, analysis types, and configurations.
"""

COLLECTION_BATCH_JOBS = "batch_jobs"


ANALYSIS_TYPE_THUMBNAIL = "thumbnail"
ANALYSIS_TYPE_TITLE_DESCRIPTION = "title_description"

ANALYSIS_TYPES = [
    ANALYSIS_TYPE_THUMBNAIL,
    ANALYSIS_TYPE_TITLE_DESCRIPTION,
]


GEMINI_MODEL = "gemini-3.5-flash-lite"

BATCH_ANALYSIS_VERSION = "2.1"
