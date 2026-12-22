"""Hidden probe for task cookware. Copied into the candidate tree only at grading time."""

import json

from pydantic import BaseModel

from analyzer.src import prompts
from analyzer.src.batch_api.prepare import _build_thumbnail_request
from analyzer.src.batch_api.schemas import ThumbnailAnalysisSchema
from analyzer.src.prompts import THUMBNAIL_SYSTEM_INSTRUCTION, THUMBNAIL_USER_PROMPT

VALUES = ["none", "pressure_cooker", "kadai", "tawa", "pot", "pan", "other"]


def _find(model, name, path=()):
    for field_name, field in model.model_fields.items():
        if field_name == name:
            return path + (field_name,), field.annotation
        annotation = field.annotation
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            found = _find(annotation, name, path + (field_name,))
            if found:
                return found
    return None


def test_fields_exist_with_plain_types():
    visible = _find(ThumbnailAnalysisSchema, "cookwareVisible")
    kind = _find(ThumbnailAnalysisSchema, "cookwareType")
    assert visible and visible[1] is bool
    assert kind and kind[1] is str
    assert visible[0][:-1] == kind[0][:-1], "both fields belong in the same section"


def _lists_values(prompt):
    return "cookwareType" in prompt and all(value in prompt for value in VALUES)


def test_prompt_lists_every_allowed_value():
    assert _lists_values(
        getattr(prompts, "THUMBNAIL_ANALYSIS_PROMPT", "") + THUMBNAIL_SYSTEM_INSTRUCTION + THUMBNAIL_USER_PROMPT
    )


def test_allowed_values_reach_gemini():
    """Only the system instruction and user prompt are sent when a response_schema is used."""
    assert _lists_values(THUMBNAIL_SYSTEM_INSTRUCTION + THUMBNAIL_USER_PROMPT)


def test_batch_request_carries_the_fields():
    schema = json.dumps(_build_thumbnail_request("UC" + "a" * 22, "dQw4w9WgXcQ", b"\xff")["request"])
    assert "cookwareVisible" in schema and "cookwareType" in schema


def test_schema_budget_still_holds():
    assert len(json.dumps(ThumbnailAnalysisSchema.model_json_schema())) <= 13_500
