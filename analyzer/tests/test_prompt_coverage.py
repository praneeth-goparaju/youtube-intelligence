"""With a response_schema, Gemini sees only the system instruction and the short user prompt, not the
long *_ANALYSIS_PROMPT template. A str field whose name or allowed values are missing from what is sent
gets free-form answers. prompt_gap_baseline.json lists the fields that already have this gap; it may
only shrink, so every new field must be named, with its allowed values, in a prompt that is sent."""

import json
import re
from pathlib import Path

import pytest
from pydantic import BaseModel

from analyzer.src.batch_api.schemas import ThumbnailAnalysisSchema, TitleDescriptionAnalysisSchema
from analyzer.src.prompts import (
    THUMBNAIL_ANALYSIS_PROMPT,
    THUMBNAIL_SYSTEM_INSTRUCTION,
    THUMBNAIL_USER_PROMPT,
    TITLE_DESC_SYSTEM_INSTRUCTION,
    TITLE_DESC_USER_PROMPT,
    TITLE_DESCRIPTION_ANALYSIS_PROMPT,
)

BASELINE = json.loads((Path(__file__).parent / "prompt_gap_baseline.json").read_text())
CASES = {
    "thumbnail": (
        ThumbnailAnalysisSchema,
        THUMBNAIL_SYSTEM_INSTRUCTION + THUMBNAIL_USER_PROMPT,
        THUMBNAIL_ANALYSIS_PROMPT,
    ),
    "title_description": (
        TitleDescriptionAnalysisSchema,
        TITLE_DESC_SYSTEM_INSTRUCTION + TITLE_DESC_USER_PROMPT,
        TITLE_DESCRIPTION_ANALYSIS_PROMPT,
    ),
}


def _str_fields(model, prefix=""):
    for name, field in model.model_fields.items():
        annotation = field.annotation
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            yield from _str_fields(annotation, f"{prefix}{name}.")
        elif annotation is str:
            yield f"{prefix}{name}"


def _fields_not_reaching_gemini(analysis_type):
    model, sent, template = CASES[analysis_type]
    allowed = dict(re.findall(r'"(\w+)": "([^"]*\|[^"]*)"', template))
    missing = set()
    for path in _str_fields(model):
        name = path.rsplit(".", 1)[-1]
        values = [v for v in allowed.get(name, "").split("|") if v]
        if name not in sent or not all(value in sent for value in values):
            missing.add(path)
    return missing


@pytest.mark.parametrize("analysis_type", CASES)
def test_new_fields_reach_gemini_with_their_allowed_values(analysis_type):
    new_gaps = _fields_not_reaching_gemini(analysis_type) - set(BASELINE[analysis_type])
    assert not new_gaps, (
        f"Name these {analysis_type} fields and their allowed values in the system instruction or the "
        f"user prompt (the *_ANALYSIS_PROMPT template is not sent with a response_schema): {sorted(new_gaps)}"
    )


@pytest.mark.parametrize("analysis_type", CASES)
def test_baseline_only_shrinks(analysis_type):
    fixed = set(BASELINE[analysis_type]) - _fields_not_reaching_gemini(analysis_type)
    assert not fixed, f"Remove these now-covered fields from prompt_gap_baseline.json: {sorted(fixed)}"
