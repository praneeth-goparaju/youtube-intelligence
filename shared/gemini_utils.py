"""Shared Gemini API utilities for YouTube Intelligence System.

This module extracts JSON from Gemini API responses.

NOTE: The extract_json_from_response function is specifically designed to strip
ALL markdown code-block wrapping (backticks, language specifiers like ```json) that
PI.dev and other harness environments struggle to render in terminal views.
"""

import json
import re
from typing import Any


def extract_json_from_response(response_text: str) -> str:
    """Extract clean JSON from Gemini response, stripping ALL markdown wrapping.

    Handles code blocks like ```json ... ``` and any leftover backtick wrappers
    that can break terminal/harness display or JSON parsing.

    Args:
        response_text: Raw response text from Gemini

    Returns:
        Cleaned JSON string ready for parsing
    """
    text = response_text.strip()

    if text.startswith("```"):
        text = re.sub(r"^```\w*\s*", "", text, flags=re.IGNORECASE)

    if text.endswith("```"):
        text = text[:-3].strip()

    while text.startswith("```") and text.endswith("```"):
        text = text[3:-3].strip()

    return text.strip()


def parse_json_response(response_text: str) -> dict[str, Any]:
    """Parse Gemini response as JSON, handling markdown formatting.

    Args:
        response_text: Raw response text from Gemini

    Returns:
        Parsed JSON as dictionary

    Raises:
        json.JSONDecodeError: If JSON parsing fails
    """
    clean_text = extract_json_from_response(response_text)
    return json.loads(clean_text)
