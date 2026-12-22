"""Combined title + description analysis prompt for Gemini.

Merges title and description analysis into a single API call.
Gemini handles only semantic fields (pattern recognition, language understanding,
hooks, keywords, content signals, recipe detection, SEO assessment).
Deterministic fields (formatting, counts, links, timestamps, hashtags,
monetization) are computed locally by local_text_features.py.

Sync and batch mode both send only TITLE_DESC_SYSTEM_INSTRUCTION and TITLE_DESC_USER_PROMPT, together
with TitleDescriptionAnalysisSchema as the response_schema. The allowed values for each string field come
from shared/allowed_values.py and are rendered into the user prompt.
"""

from shared.allowed_values import TITLE_DESC_ALLOWED_VALUES, TITLE_DESC_FREE_TEXT, render_field_guide

TITLE_DESC_SYSTEM_INSTRUCTION = (
    "You are an expert YouTube title and description analyst. Analyze titles "
    "across all content types including cooking, travel, vlogs, tech, education, "
    "entertainment, news, lifestyle, gaming, health, reviews, and more. "
    "Focus on SEMANTIC analysis: language understanding, transliteration detection, "
    "code-switching patterns, power words, emotional triggers, keyword extraction, "
    "niche classification, and content type detection. "
    "The description provides context that should inform title analysis "
    "(e.g., ingredient lists confirm isRecipe, location mentions confirm travel content). "
    "Do NOT analyze formatting, character counts, emoji presence, link patterns, "
    "timestamps, hashtags, or monetization signals — those are handled separately. "
    "Output raw JSON only."
)

TITLE_DESC_USER_PROMPT = (
    "Analyze this YouTube video title AND description together.\n\n"
    "\nTITLE ANALYSIS (semantic fields only):\n"
    "1. STRUCTURE  - Pattern type (e.g., 'topic | translation | modifier'), patternType\n"
    "2. LANGUAGE   - Transliteration detection, code-switching style, "
    "       Telugu/English word lists (comma-separated), readability. Do NOT return scripts, languages, or ratios.\n"
    "3. HOOKS & TRIGGERS - Question type/word, number context, power words, "
    "       emotional triggers, hook strength. Do NOT return isQuestion, hasNumber, or numbers.\n"
    "4. KEYWORDS   - Primary/secondary keywords, search intent, niche/sub-niche, SEO\n"
    "5. CONTENT SIGNALS - Content type (one listed contentType value), "
    "       series detection, collaborations, brand mentions\n\n"
    "\nDESCRIPTION ANALYSIS (semantic fields only):\n"
    "1. STRUCTURE QUALITY - Is it well organized? Does the first line hook the reader?\n"
    "2. RECIPE CONTENT  - Ingredients, instructions, cooking time (if applicable)\n"
    "3. COMMENT QUESTION - The specific question asked to drive comments\n"
    "4. SEO             - Keyword placement, density, internal linking quality\n\n"
    "Do NOT analyze: formatting, character counts, emoji lists, link patterns, "
    "timestamps, hashtags, CTAs (subscribe/like/comment), or monetization signals.\n\n"
    "For word lists (powerWords, transliteratedWords, etc.), return comma-separated strings, not arrays.\n\n"
    + render_field_guide(TITLE_DESC_ALLOWED_VALUES, TITLE_DESC_FREE_TEXT)
)
