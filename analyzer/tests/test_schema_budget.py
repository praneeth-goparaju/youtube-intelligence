"""Gemini rejects response schemas past ~13.5k chars of JSON, so every schema must stay under that."""

import json
from typing import get_args

import pytest
from pydantic import BaseModel

from analyzer.src.batch_api.prepare import _pydantic_to_schema
from analyzer.src.batch_api.schemas import ThumbnailAnalysisSchema, TitleDescriptionAnalysisSchema

RESPONSE_SCHEMA_BUDGET_CHARS = 13_500


@pytest.mark.parametrize("model", [ThumbnailAnalysisSchema, TitleDescriptionAnalysisSchema])
def test_response_schema_stays_under_gemini_budget(model):
    sync_size = len(json.dumps(model.model_json_schema()))
    batch_size = len(json.dumps(_pydantic_to_schema(model)))
    largest = max(sync_size, batch_size)
    assert largest <= RESPONSE_SCHEMA_BUDGET_CHARS, (
        f"{model.__name__} response_schema is {largest} chars, over the {RESPONSE_SCHEMA_BUDGET_CHARS} budget. "
        "Move deterministic fields to local_text_features.py or collapse lists into comma-separated str."
    )


def test_batch_schema_has_no_refs():
    for model in (ThumbnailAnalysisSchema, TitleDescriptionAnalysisSchema):
        text = json.dumps(_pydantic_to_schema(model))
        assert "$ref" not in text and "$defs" not in text


def _fields(model):
    for name, field in model.model_fields.items():
        yield f"{model.__name__}.{name}", field
        if isinstance(field.annotation, type) and issubclass(field.annotation, BaseModel):
            yield from _fields(field.annotation)


@pytest.mark.parametrize("model", [ThumbnailAnalysisSchema, TitleDescriptionAnalysisSchema])
def test_schema_has_no_optional_or_described_fields(model):
    """Optional fields and descriptions multiply Gemini constraint states; prompts carry the enum values."""
    for path, field in _fields(model):
        assert field.description is None, f"{path} has a Field description"
        assert type(None) not in get_args(field.annotation), f"{path} is Optional"


ALLOWED_LEAF_TYPES = {bool, int, float, str, list[str]}


@pytest.mark.parametrize("model", [ThumbnailAnalysisSchema, TitleDescriptionAnalysisSchema])
def test_schema_uses_only_plain_types(model):
    """Literal, Enum and nested lists add constraint states; enum values belong in the prompt."""
    for path, field in _fields(model):
        annotation = field.annotation
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            continue
        if get_args(annotation) and get_args(annotation)[0] is not str:
            item = get_args(annotation)[0]
            assert isinstance(item, type) and issubclass(item, BaseModel), f"{path} is {annotation}"
            continue
        assert annotation in ALLOWED_LEAF_TYPES, f"{path} is {annotation}; use bool, int, float, str or list[str]"
