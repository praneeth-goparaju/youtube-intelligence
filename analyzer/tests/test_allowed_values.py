from shared.allowed_values import normalize_analysis, normalize_value, split_words

LOCATIONS = ("kitchen", "street", "other")
SHARPNESS = ("blurry", "acceptable", "sharp")
FACE_POSITIONS = ("center", "top-left", "none")


def test_formatting_variants_become_the_listed_value():
    assert normalize_value(" Top Left ", FACE_POSITIONS, map_unknown=False) == "top-left"
    assert normalize_value("top_left", FACE_POSITIONS, map_unknown=False) == "top-left"


def test_absent_answers_become_none_where_listed():
    assert normalize_value("N/A", FACE_POSITIONS, map_unknown=True) == "none"
    assert normalize_value("", SHARPNESS, map_unknown=True) == "other"


def test_unlisted_answers_are_kept_on_save_and_bucketed_for_insights():
    assert normalize_value("Rooftop", LOCATIONS, map_unknown=False) == "rooftop"
    assert normalize_value("Rooftop", LOCATIONS, map_unknown=True) == "other"


def test_non_strings_are_left_alone():
    assert normalize_value(None, LOCATIONS, map_unknown=True) is None


def test_analysis_documents_are_normalized_in_place():
    analysis = {"scene": {"location": "Kitchen", "props": ["Pan"]}, "technicalQuality": {"sharpness": "sharp"}}
    assert normalize_analysis(analysis, "thumbnail", map_unknown=True) == 1
    assert analysis == {"scene": {"location": "kitchen", "props": ["Pan"]}, "technicalQuality": {"sharpness": "sharp"}}


def test_missing_sections_and_unknown_types_are_skipped():
    assert normalize_analysis({"scene": None}, "thumbnail", map_unknown=True) == 0
    assert normalize_analysis({"x": "y"}, "legacy", map_unknown=True) == 0


def test_answers_that_name_nothing_are_no_words():
    assert split_words("Millet, none, N/A, , nan, దోస") == ["Millet", "nan", "దోస"]
    assert split_words(["Millet", "None", None]) == ["Millet"]
    assert split_words(None) == []
