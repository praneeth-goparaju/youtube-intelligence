"""Batch request keys must parse back to the same channel and video IDs."""

import pytest

from analyzer.src.batch_api.import_results import _parse_result_key
from analyzer.src.batch_api.prepare import _build_thumbnail_request, _build_title_description_request

CHANNEL = "UC" + "a1B2c3D4e5F6g7H8i9J0kL"
VIDEOS = ["dQw4w9WgXcQ", "a_b-c_d-e_f", "UC_xx_UC_yy"]


@pytest.mark.parametrize("video_id", VIDEOS)
def test_keys_round_trip_for_both_analysis_types(video_id):
    requests = {
        "thumbnail": _build_thumbnail_request(CHANNEL, video_id, b"\xff\xd8"),
        "title_description": _build_title_description_request(CHANNEL, video_id, "Title", "Description"),
    }
    for analysis_type, request in requests.items():
        assert _parse_result_key(request["key"], analysis_type) == (CHANNEL, video_id)


def test_keys_with_the_wrong_suffix_or_shape_are_rejected():
    assert _parse_result_key(f"{CHANNEL}_dQw4w9WgXcQ_thumbnail", "title_description") == ("", "")
    assert _parse_result_key("UCshort_dQw4w9WgXcQ_thumbnail", "thumbnail") == ("", "")
    assert _parse_result_key(f"{CHANNEL}_tooShort_thumbnail", "thumbnail") == ("", "")
