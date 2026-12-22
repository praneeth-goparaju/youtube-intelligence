"""Thumbnail analysis prompt for Gemini Vision.

Sync and batch mode both send only THUMBNAIL_SYSTEM_INSTRUCTION and THUMBNAIL_USER_PROMPT, together with
ThumbnailAnalysisSchema as the response_schema. The schema carries field names and types; the allowed
values for each string field come from shared/allowed_values.py and are rendered into the user prompt.
"""

from shared.allowed_values import THUMBNAIL_ALLOWED_VALUES, THUMBNAIL_FREE_TEXT, render_field_guide

THUMBNAIL_SYSTEM_INSTRUCTION = (
    "You are an expert YouTube thumbnail analyst. Analyze thumbnails across "
    "all content types including cooking, travel, vlogs, tech, education, "
    "entertainment, news, lifestyle, gaming, health, and reviews. "
    "Evaluate scene/setting, composition, visual elements, text overlays, "
    "graphics, branding, psychological triggers, and technical quality. "
    "Detect all languages and scripts present (Telugu, Hindi, English, etc.). "
    "If food is visible, analyze it in detail. If not, mark food fields as absent. "
    "Provide accurate, detailed analysis with specific observations and output valid JSON only."
)

THUMBNAIL_USER_PROMPT = (
    "Analyze this YouTube video thumbnail image.\n\n"
    "\nEVALUATION CATEGORIES:\n"
    "1. SCENE      - Setting (indoor/outdoor), location type, background, props, content category\n"
    "2. COMPOSITION - Layout type, grid structure, visual balance, focal points, depth of field\n"
    "3. HUMAN PRESENCE - Face detection, expressions, body language, eye contact, gestures\n"
    "4. TEXT ELEMENTS - Text content, languages/scripts detected, styling, purpose, coverage\n"
    "5. COLORS      - Dominant colors with hex codes, palette mood, contrast, saturation\n"
    "6. FOOD (if visible) - Dish identification, category, cuisine, presentation, appetite appeal (1-10). If absent, set foodPresent=false.\n"
    "7. GRAPHICS    - Arrows, circles, borders, badges, split screens, glow/shadow effects\n"
    "8. BRANDING    - Channel logo, name visibility, style consistency\n"
    "9. PSYCHOLOGY  - Triggers (curiosity, social proof, urgency, aspiration, relatability, etc.), emotional intensity\n"
    "10. TECHNICAL QUALITY - Resolution, sharpness, lighting, framing\n"
    "11. SCORES     - Clickability, clarity, professionalism, uniqueness, appetite appeal, emotional impact (all 1-10)\n"
    "\n" + render_field_guide(THUMBNAIL_ALLOWED_VALUES, THUMBNAIL_FREE_TEXT)
)
