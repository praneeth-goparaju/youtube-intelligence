"""Provenance metadata for analysis result documents.

Every analysis document — sync or batch, thumbnail or title_description —
should carry identical provenance fields. Centralizing the stamping here keeps
modelUsed / analysisVersion single-sourced so they cannot drift between the
sync analyzers and the batch import path (as analysisVersion previously did).
"""

from datetime import UTC, datetime
from typing import Any

from shared.allowed_values import normalize_analysis
from shared.constants import BATCH_ANALYSIS_VERSION, GEMINI_MODEL


def stamp_analysis_metadata(result: dict[str, Any]) -> dict[str, Any]:
    """Stamp standard provenance fields onto an analysis result in place.

    Sets analyzedAt (UTC ISO timestamp), modelUsed, and analysisVersion, then
    returns the same dict for convenience.
    """
    # Preserve the existing UTC string representation stored in Firestore.
    result["analyzedAt"] = datetime.now(UTC).replace(tzinfo=None).isoformat()
    result["modelUsed"] = GEMINI_MODEL
    result["analysisVersion"] = BATCH_ANALYSIS_VERSION
    return result


def normalize_allowed_values(result: dict[str, Any], analysis_type: str) -> dict[str, Any]:
    """Fix the formatting of allowed-value fields before saving ("Close Up" becomes "close-up").

    Answers outside the list are kept as Gemini gave them (cleaned up); insights maps them to "other".
    """
    normalize_analysis(result, analysis_type, map_unknown=False)
    return result
