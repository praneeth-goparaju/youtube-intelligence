"""Allowed values for every Gemini string field, shared by the analyzer prompts and the insights phase.

The response_schema keeps every leaf a plain ``str`` (enums and descriptions cost Gemini constraint states),
so these lists reach Gemini through the user prompt instead. This module is the single source for:

- the value lists rendered into ``THUMBNAIL_USER_PROMPT`` and ``TITLE_DESC_USER_PROMPT``,
- formatting clean-up when the analyzer saves a result (``"Close Up"`` becomes ``"close-up"``),
- mapping unlisted answers to ``"other"`` when insights profiles them, so a field never exceeds the
  profiler's category limit and older analyses written before the lists were sent stay usable.

Every ``str`` field in ``analyzer/src/batch_api/schemas.py`` must appear in exactly one of the
``*_ALLOWED_VALUES`` or ``*_FREE_TEXT`` tables (enforced by ``analyzer/tests/test_prompt_coverage.py``).
"""

import re
from typing import Any

THUMBNAIL_ALLOWED_VALUES: dict[str, tuple[str, ...]] = {
    "scene.settingType": ("indoor", "outdoor", "studio", "mixed"),
    "scene.location": (
        "kitchen",
        "restaurant",
        "street",
        "market",
        "nature",
        "city",
        "home",
        "studio",
        "vehicle",
        "landmark",
        "office",
        "gym",
        "temple",
        "farm",
        "beach",
        "hotel",
        "other",
    ),
    "scene.timeOfDay": ("day", "night", "golden-hour", "not-visible"),
    "scene.thumbnailStyle": (
        "photographic",
        "graphic-design",
        "screenshot",
        "mixed-media",
        "illustration",
        "cinematic",
    ),
    "scene.contentCategory": (
        "cooking",
        "travel",
        "vlog",
        "tech",
        "education",
        "entertainment",
        "news",
        "lifestyle",
        "review",
        "gaming",
        "health",
        "agriculture",
        "devotional",
        "interview",
        "food-review",
        "street-food",
        "fitness",
        "comedy",
        "music",
        "other",
    ),
    "composition.layoutType": ("split-screen", "single-focus", "collage", "text-heavy", "minimal"),
    "composition.gridStructure": ("rule-of-thirds", "centered", "asymmetric", "golden-ratio", "mixed"),
    "composition.visualBalance": ("balanced", "left-heavy", "right-heavy", "top-heavy", "bottom-heavy"),
    "composition.negativeSpace": ("minimal", "moderate", "heavy"),
    "composition.complexity": ("simple", "medium", "complex", "cluttered"),
    "composition.depthOfField": ("shallow", "deep", "flat"),
    "humanPresence.facePosition": (
        "center",
        "left",
        "right",
        "top",
        "bottom",
        "top-left",
        "top-right",
        "bottom-left",
        "bottom-right",
        "none",
    ),
    "humanPresence.faceSize": ("small", "medium", "large", "dominant", "none"),
    "humanPresence.expression": (
        "happy",
        "surprised",
        "shocked",
        "curious",
        "neutral",
        "excited",
        "disgusted",
        "thinking",
        "sad",
        "angry",
        "proud",
        "none",
    ),
    "humanPresence.expressionIntensity": ("subtle", "moderate", "high", "extreme", "none"),
    "humanPresence.bodyPortion": ("face-only", "upper", "half", "full", "none"),
    "humanPresence.handGesture": ("none", "thumbs-up", "pointing", "holding-item", "peace", "ok", "namaste", "waving"),
    "humanPresence.pointingAt": ("food", "text", "product", "person", "camera", "off-screen", "nothing", "none"),
    "humanPresence.lookingDirection": (
        "camera",
        "left",
        "right",
        "down",
        "up",
        "at-food",
        "at-object",
        "at-scenery",
        "none",
    ),
    "textElements.primaryText.language": ("english", "telugu", "hindi", "other", "none"),
    "textElements.primaryText.script": ("latin", "telugu", "devanagari", "none"),
    "textElements.primaryText.position": (
        "top",
        "bottom",
        "center",
        "left",
        "right",
        "top-left",
        "top-right",
        "bottom-left",
        "bottom-right",
        "none",
    ),
    "textElements.primaryText.size": ("small", "medium", "large", "none"),
    "textElements.primaryText.color": (
        "white",
        "black",
        "red",
        "yellow",
        "green",
        "blue",
        "orange",
        "pink",
        "purple",
        "gold",
        "brown",
        "none",
    ),
    "textElements.primaryText.backgroundColor": (
        "white",
        "black",
        "red",
        "yellow",
        "green",
        "blue",
        "orange",
        "pink",
        "purple",
        "gold",
        "brown",
        "none",
        "transparent",
    ),
    "textElements.primaryText.fontStyle": ("bold-sans", "script", "handwritten", "decorative", "none"),
    "textElements.numberType": ("view-count", "list-number", "price", "time", "quantity", "none"),
    "colors.palette": ("warm", "cool", "neutral", "mixed"),
    "colors.mood": (
        "energetic",
        "calm",
        "appetizing",
        "professional",
        "playful",
        "dramatic",
        "mysterious",
        "warm",
        "luxurious",
        "adventurous",
        "informative",
    ),
    "colors.contrast": ("low", "medium", "high"),
    "colors.saturation": ("desaturated", "medium", "high", "vivid"),
    "colors.brightness": ("dark", "medium", "bright"),
    "colors.backgroundType": ("solid", "gradient", "image", "blurred", "transparent"),
    "colors.backgroundColor": (
        "white",
        "black",
        "red",
        "yellow",
        "green",
        "blue",
        "orange",
        "pink",
        "purple",
        "gold",
        "brown",
        "grey",
        "multi-color",
    ),
    "colors.colorHarmony": ("monochromatic", "complementary", "triadic", "analogous"),
    "food.dishCategory": (
        "rice",
        "curry",
        "snack",
        "dessert",
        "bread",
        "indo-chinese",
        "breakfast",
        "beverage",
        "biryani",
        "chutney",
        "pickle",
        "sweet",
        "other",
        "none",
    ),
    "food.cuisineType": (
        "south-indian",
        "north-indian",
        "hyderabadi",
        "andhra",
        "telangana",
        "indo-chinese",
        "street-food",
        "continental",
        "fusion",
        "other",
        "none",
    ),
    "food.presentation": ("close-up", "plated", "cooking-process", "ingredients", "before-after", "none"),
    "food.platingStyle": ("rustic", "elegant", "home-style", "restaurant", "none"),
    "food.container": ("plate", "bowl", "pot", "pan", "banana-leaf", "hand", "glass", "tray", "other", "none"),
    "food.freshness": ("low", "medium", "high"),
    "food.colorVibrancy": ("low", "medium", "high"),
    "food.portionSize": ("small", "medium", "generous", "huge"),
    "food.cookingStage": ("raw", "in-progress", "finished"),
    "graphics.arrowColor": (
        "white",
        "black",
        "red",
        "yellow",
        "green",
        "blue",
        "orange",
        "pink",
        "purple",
        "gold",
        "none",
    ),
    "graphics.arrowStyle": ("straight", "curved", "hand-drawn", "none"),
    "graphics.arrowPointingTo": ("food", "text", "person", "product", "price", "comparison-item", "off-screen", "none"),
    "graphics.borderColor": (
        "white",
        "black",
        "red",
        "yellow",
        "green",
        "blue",
        "orange",
        "pink",
        "purple",
        "gold",
        "none",
    ),
    "graphics.borderStyle": ("solid", "dashed", "glow", "shadow", "none"),
    "graphics.badgeType": ("new", "viral", "view-count", "trending", "episode-number", "none"),
    "graphics.logoPosition": ("top-left", "top-right", "bottom-left", "bottom-right", "center", "none"),
    "branding.logoPlacement": ("top-left", "top-right", "bottom-left", "bottom-right", "center", "none"),
    "branding.professionalQuality": ("amateur", "medium", "high", "professional"),
    "psychology.primaryEmotion": (
        "curiosity",
        "excitement",
        "appetite",
        "nostalgia",
        "amusement",
        "awe",
        "inspiration",
        "fear",
        "anger",
        "surprise",
        "wanderlust",
        "satisfaction",
        "empathy",
        "pride",
        "disgust",
        "none",
    ),
    "psychology.emotionalIntensity": ("low", "moderate", "high"),
    "technicalQuality.resolution": ("low", "medium", "high"),
    "technicalQuality.sharpness": ("blurry", "acceptable", "sharp"),
    "technicalQuality.lighting": ("poor", "natural", "professional", "studio"),
    "technicalQuality.noiseLevel": ("high", "medium", "low"),
    "technicalQuality.framing": ("poor", "acceptable", "good", "excellent"),
    "technicalQuality.exposure": ("underexposed", "correct", "overexposed"),
}

THUMBNAIL_FREE_TEXT: dict[str, str] = {
    "textElements.primaryText.content": "text content or none",
    "textElements.numberValue": "value or none",
    "food.mainDish": "dish name or none",
    "graphics.badgeText": "text or none",
}

TITLE_DESC_ALLOWED_VALUES: dict[str, tuple[str, ...]] = {
    "structure.patternType": ("single", "segmented", "question", "list", "statement"),
    "language.codeSwitchStyle": ("translation", "mixed", "parallel", "none"),
    "language.teluguReadability": ("easy", "medium", "difficult"),
    "hooks.questionType": ("how", "why", "what", "which", "can", "should", "none"),
    "hooks.numberContext": ("list", "time", "money", "quantity", "ranking", "year", "none"),
    "hooks.hookStrength": ("weak", "moderate", "strong", "viral"),
    "keywords.primaryKeywordPosition": ("start", "middle", "end"),
    "keywords.searchIntent": (
        "how-to",
        "review",
        "comparison",
        "information",
        "entertainment",
        "travel",
        "shopping",
        "news",
    ),
    "keywords.niche": (
        "cooking",
        "travel",
        "entertainment",
        "tech",
        "vlog",
        "education",
        "news",
        "lifestyle",
        "gaming",
        "health",
        "agriculture",
        "devotional",
        "food-review",
        "street-food",
        "fitness",
        "comedy",
        "music",
        "other",
    ),
    "keywords.trendingPotential": ("low", "medium", "high"),
    "keywords.keywordCompetition": ("low", "medium", "high", "extreme"),
    "contentSignals.contentType": (
        "recipe",
        "tutorial",
        "review",
        "vlog",
        "challenge",
        "reaction",
        "comparison",
        "list",
        "storytime",
        "unboxing",
        "explainer",
        "news",
        "travel",
        "interview",
        "comedy",
        "music",
        "other",
    ),
    "contentSignals.brandPosition": ("start", "middle", "end", "none"),
    "descriptionAnalysis.seo.internalLinking": ("none", "minimal", "good", "excellent"),
}

TITLE_DESC_FREE_TEXT: dict[str, str] = {
    "structure.pattern": "pattern description like 'topic | translation | modifier'",
    "language.transliteratedWords": "comma-separated list",
    "language.teluguWords": "comma-separated Telugu words",
    "language.englishWords": "comma-separated English words",
    "hooks.questionWord": "word or none",
    "hooks.powerWords": "comma-separated power words",
    "hooks.powerWordCategories": "comma-separated from: exclusivity, urgency, curiosity, quality, emotion",
    "hooks.primaryHook": "description of main hook",
    "keywords.primaryKeyword": "main keyword",
    "keywords.secondaryKeywords": "comma-separated keywords",
    "keywords.subNiche": "description",
    "keywords.microNiche": "description or none",
    "contentSignals.seriesName": "name or none",
    "contentSignals.episodeNumber": "number or none",
    "contentSignals.collaboratorMentioned": "name or none",
    "contentSignals.brandMentioned": "name or none",
    "descriptionAnalysis.ctas.commentQuestion": "question text or none",
}


ALLOWED_VALUES: dict[str, dict[str, tuple[str, ...]]] = {
    "thumbnail": THUMBNAIL_ALLOWED_VALUES,
    "title_description": TITLE_DESC_ALLOWED_VALUES,
}

OTHER = "other"
NONE = "none"
_ABSENT = {"", "n/a", "na", "null", "nan", "not-applicable", "not-present", "absent"}
_NO_WORD = (_ABSENT | {NONE}) - {"nan"}  # "nan" is also a bread


def _canonical(value: str) -> str:
    """Lowercase and join words with hyphens, the format every allowed value uses."""
    return re.sub(r"-{2,}", "-", re.sub(r"[\s_]+", "-", value.strip().lower())).strip("-")


def is_absent(value: Any) -> bool:
    """Tell whether a free-text answer names nothing, such as "none", "N/A" or an empty text."""
    return not isinstance(value, str) or _canonical(value) in _NO_WORD


def split_words(value: Any) -> list[str]:
    """Split a comma-separated answer into its words. Analyses from before February 2026 have a list instead."""
    words = value.split(",") if isinstance(value, str) else value if isinstance(value, list) else []
    return [word.strip() for word in words if not is_absent(word)]


def normalize_value(value: Any, allowed: tuple[str, ...], *, map_unknown: bool) -> Any:
    """Return ``value`` in the canonical form of ``allowed``.

    Formatting differences are always fixed and empty or "n/a" answers become "none" where "none" is
    allowed. With ``map_unknown`` an answer that is still not listed becomes "other"; without it, the
    cleaned answer is kept so the stored analysis does not lose what Gemini said.
    """
    if not isinstance(value, str):
        return value
    canonical = _canonical(value)
    if canonical in allowed:
        return canonical
    if canonical in _ABSENT and NONE in allowed:
        return NONE
    return OTHER if map_unknown else canonical


def normalize_analysis(analysis: dict[str, Any], analysis_type: str, *, map_unknown: bool) -> int:
    """Normalize the allowed-value fields of one analysis document in place.

    Returns:
        The number of fields whose value changed.
    """
    changed = 0
    for path, allowed in ALLOWED_VALUES.get(analysis_type, {}).items():
        *parents, leaf = path.split(".")
        node: Any = analysis
        for key in parents:
            node = node.get(key) if isinstance(node, dict) else None
        if not isinstance(node, dict) or leaf not in node:
            continue
        normalized = normalize_value(node[leaf], allowed, map_unknown=map_unknown)
        if normalized != node[leaf]:
            node[leaf] = normalized
            changed += 1
    return changed


def render_field_guide(allowed_values: dict[str, tuple[str, ...]], free_text: dict[str, str]) -> str:
    """Render the value lists as prompt text: one ``path: a|b|c`` line per field."""
    lines = [
        "FIELD VALUES - give each field below exactly one of its listed values, spelled as shown. "
        'Use "none" when the element is absent and "none" is listed. Use "other" only when it is listed '
        "and no listed value fits.",
        *(f"{path}: {'|'.join(values)}" for path, values in allowed_values.items()),
        "",
        "FREE-TEXT FIELDS:",
        *(f"{path}: {hint}" for path, hint in free_text.items()),
    ]
    return "\n".join(lines)
