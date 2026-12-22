"""With a response_schema, Gemini sees only the system instruction and the short user prompt. Every str field
must be listed in shared/allowed_values.py, either with its allowed values or as free text, and that entry
must reach Gemini in the prompt that is sent; otherwise Gemini invents its own labels for the field."""

import pytest
from pydantic import BaseModel

from analyzer.src.batch_api.prepare import _build_thumbnail_request, _build_title_description_request
from analyzer.src.batch_api.schemas import ThumbnailAnalysisSchema, TitleDescriptionAnalysisSchema
from analyzer.src.prompts import (
    THUMBNAIL_SYSTEM_INSTRUCTION,
    THUMBNAIL_USER_PROMPT,
    TITLE_DESC_SYSTEM_INSTRUCTION,
    TITLE_DESC_USER_PROMPT,
)
from shared.allowed_values import (
    THUMBNAIL_ALLOWED_VALUES,
    THUMBNAIL_FREE_TEXT,
    TITLE_DESC_ALLOWED_VALUES,
    TITLE_DESC_FREE_TEXT,
)

CASES = {
    "thumbnail": (
        ThumbnailAnalysisSchema,
        THUMBNAIL_SYSTEM_INSTRUCTION + THUMBNAIL_USER_PROMPT,
        THUMBNAIL_ALLOWED_VALUES,
        THUMBNAIL_FREE_TEXT,
    ),
    "title_description": (
        TitleDescriptionAnalysisSchema,
        TITLE_DESC_SYSTEM_INSTRUCTION + TITLE_DESC_USER_PROMPT,
        TITLE_DESC_ALLOWED_VALUES,
        TITLE_DESC_FREE_TEXT,
    ),
}


def _str_fields(model, prefix=""):
    for name, field in model.model_fields.items():
        annotation = field.annotation
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            yield from _str_fields(annotation, f"{prefix}{name}.")
        elif annotation is str:
            yield f"{prefix}{name}"


@pytest.mark.parametrize("analysis_type", CASES)
def test_every_str_field_is_listed_once(analysis_type):
    model, _, allowed, free = CASES[analysis_type]
    fields = set(_str_fields(model))
    assert not fields - allowed.keys() - free.keys(), "Add these fields to shared/allowed_values.py"
    assert not (allowed.keys() | free.keys()) - fields, "These shared/allowed_values.py entries are not schema fields"
    assert not allowed.keys() & free.keys()


@pytest.mark.parametrize("analysis_type", CASES)
def test_every_field_reaches_gemini_with_its_allowed_values(analysis_type):
    _, sent, allowed, free = CASES[analysis_type]
    for path, values in allowed.items():
        assert f"{path}: {'|'.join(values)}" in sent
    for path, hint in free.items():
        assert f"{path}: {hint}" in sent


@pytest.mark.parametrize("analysis_type", CASES)
def test_allowed_values_are_canonical(analysis_type):
    """Normalization lowercases and hyphenates answers, so listed values must already be in that form."""
    _, _, allowed, _ = CASES[analysis_type]
    for path, values in allowed.items():
        assert len(values) == len(set(values)), path
        for value in values:
            assert value == value.strip().lower() and " " not in value and "_" not in value, (path, value)


def test_batch_requests_send_the_same_prompts():
    thumbnail = _build_thumbnail_request("UC" + "a" * 22, "dQw4w9WgXcQ", b"\xff")["request"]
    text = _build_title_description_request("UC" + "a" * 22, "dQw4w9WgXcQ", "Title", "Description")["request"]
    assert thumbnail["contents"][0]["parts"][0]["text"] == THUMBNAIL_USER_PROMPT
    assert text["contents"][0]["parts"][0]["text"].startswith(TITLE_DESC_USER_PROMPT)
