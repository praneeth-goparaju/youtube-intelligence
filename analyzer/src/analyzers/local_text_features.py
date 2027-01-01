"""Local (non-LLM) feature extraction for title + description analysis.

Computes deterministic fields that don't require semantic understanding:
character counts, emoji detection, URL/link patterns, hashtag parsing,
bracket detection, CTA keyword matching, monetization signals, etc.

These fields are merged with Gemini's semantic analysis to form the
complete title_description analysis document.
"""

import re
import unicodedata
from typing import Any
from urllib.parse import urlsplit

_LATIN_RE = re.compile(r"[a-zA-Z]")

# (script, language it is counted as, characters)
_SCRIPTS = [
    ("latin", "english", _LATIN_RE),
    ("telugu", "telugu", re.compile(r"[\u0C00-\u0C7F]")),
    ("devanagari", "hindi", re.compile(r"[\u0900-\u097F]")),
    ("tamil", "tamil", re.compile(r"[\u0B80-\u0BFF]")),
    ("kannada", "kannada", re.compile(r"[\u0C80-\u0CFF]")),
    ("malayalam", "malayalam", re.compile(r"[\u0D00-\u0D7F]")),
    ("bengali", "bengali", re.compile(r"[\u0980-\u09FF]")),
    ("gujarati", "gujarati", re.compile(r"[\u0A80-\u0AFF]")),
    ("gurmukhi", "punjabi", re.compile(r"[\u0A00-\u0A7F]")),
    ("odia", "odia", re.compile(r"[\u0B00-\u0B7F]")),
]

# Vowel signs and accents are separate characters that belong to the letter before them, and \w leaves them out.
# The two joiners only change how letters are drawn.
_MARKS = "".join(chr(c) for c in range(0x0300, 0x2000) if unicodedata.category(chr(c)) in ("Mn", "Mc")) + "\u200c\u200d"

_EMOJI_CHARS = (
    "\U0001f600-\U0001f64f"
    "\U0001f300-\U0001f5ff"
    "\U0001f680-\U0001f6ff"
    "\U0001f1e0-\U0001f1ff"
    "\U0001f900-\U0001f9ff"
    "\U0001fa00-\U0001fa6f"
    "\U0001fa70-\U0001faff"
    "\U00002600-\U000026ff"
    "\U00002702-\U000027bf"
    "\U0001f200-\U0001f251"
)
# The joiner and the variation selector are part of an emoji only after one. Several scripts use the joiner in words.
_EMOJI_RE = re.compile(f"[{_EMOJI_CHARS}][{_EMOJI_CHARS}\u200d\ufe0f]*")


_ROUND_BRACKET_RE = re.compile(r"\(([^)]*)\)")
_SQUARE_BRACKET_RE = re.compile(r"\[([^\]]*)\]")
_CURLY_BRACKET_RE = re.compile(r"\{([^}]*)\}")

_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_HASHTAG_RE = re.compile(rf"#[\w{_MARKS}]+")
_NUMBER_RE = re.compile(r"\d+")
_SPECIAL_CHAR_RE = re.compile(rf"[^\w\s{_MARKS}\ufe0f]")
_QUESTION_RE = re.compile(r"[?？]")


_TIMESTAMP_RE = re.compile(r"\d{1,2}:\d{2}")
_URL_RE = re.compile(r'https?://[^\s<>"\']+', re.IGNORECASE)

_SOCIAL_DOMAINS = {
    "instagram.com",
    "twitter.com",
    "x.com",
    "facebook.com",
    "fb.com",
    "tiktok.com",
    "snapchat.com",
    "threads.net",
    "linkedin.com",
}
_AFFILIATE_DOMAINS = {
    "amzn.to",
    "bit.ly",
    "tinyurl.com",
    "goo.gl",
    "shorte.st",
    "adf.ly",
    "linktr.ee",
    "shrinkme.io",
}
_AFFILIATE_PATTERNS = {"tag=", "ref=", "affiliate", "/dp/", "/gp/"}

_SUBSCRIBE_RE = re.compile(r"\b(?:subscribed?|sub\s+to)\b", re.IGNORECASE)
# "like" alone is an ordinary word ("dishes like biryani"), so only the forms of a request count.
_AND = r"\s*(?:,|&|\+|\||/|\band\b)\s*"
_ASK = r"(?:share|subscribe|comment|follow)"
_LIKE_RE = re.compile(
    r"👍|\b(?:"
    r"liked?\s+(?:this|the|my|our)\s+(?:video|page)|"
    rf"like{_AND}{_ASK}|{_ASK}{_AND}like|"
    r"(?:please|forget\s+to|remember\s+to)\s+like|"
    r"like\s+button|(?:a|your)\s+like(?!-)|"
    # "like it", in Hindi, Telugu, Tamil, Kannada and Malayalam
    r"like\s+(?:karo|karen?|karein|kariye|kijiye|chey+andi|chey+i|cheseyandi|pannunga|madi|chey+uka)"
    r")\b",
    re.IGNORECASE,
)
_COMMENT_RE = re.compile(r"\bcomment(?:s|ed)?\b", re.IGNORECASE)

_SPONSOR_RE = re.compile(
    r"#ad\b|\b(?:sponsor(?:ed|ship)?|paid\s+(?:promotion|partnership)|"
    r"brand\s+partner(?:ship)?|collab(?:oration)?\s+with)\b",
    re.IGNORECASE,
)
_DISCLOSURE_RE = re.compile(
    r"(?:\bdisclosure\b|#sponsored\b|#ad\b|\bpaid\s+promotion\b|\bcontains?\s+paid\b|"
    r"\bincludes?\s+paid\b|#paidpartnership\b)",
    re.IGNORECASE,
)
_DISCOUNT_RE = re.compile(
    r"\b(?:(?:use|promo|discount|coupon)\s+code\b\s*[:=-]?|code\s*:)\s*[A-Za-z0-9][A-Za-z0-9_-]*",
    re.IGNORECASE,
)
_OTHER_CODE_RE = re.compile(
    r"\b(?:pin|zip|postal|area|branch|ifsc|swift|hsn|qr|source|dress)[\s-]*code\s*:", re.IGNORECASE
)
# "store" and "shop" alone are ordinary words ("store in the fridge").
_MERCH_RE = re.compile(
    r"\b(?:merch(?:andise)?|(?:my|our)\s+(?:online\s+|official\s+)?(?:shop|store)|teespring|spreadshop)\b|"
    r"\b(?:shop|store)\s*:\s*https?://|"
    r"https?://(?:www\.)?(?:(?:shop|store)\.|[\w-]+\.myshopify\.com|bonfire\.com)",
    re.IGNORECASE,
)
_DONATION_RE = re.compile(
    r"\b(?:patreon|ko-?fi|buymeacoffee|buy\s*me\s*a\s*coffee|"
    r"paypal\.me|venmo|cash\s*app|superchat|super\s*thanks|"
    r"member(?:ship)?s?\s*join)\b",
    re.IGNORECASE,
)


def _count_chars(text: str, pattern: re.Pattern) -> int:
    """Count characters matching a regex pattern."""
    return len(pattern.findall(text))


def _extract_emojis(text: str) -> list[str]:
    """Extract individual emoji characters from text."""
    emojis = []
    for char in text:
        # Symbols below U+2000 are signs in a text, such as the degree sign.
        is_symbol = ord(char) >= 0x2000 and unicodedata.category(char) in ("So", "Sk")
        if is_symbol or _EMOJI_RE.match(char):
            emojis.append(char)
    for match in _EMOJI_RE.finditer(text):
        seq = match.group().replace("\ufe0f", "").replace("\u200d", "")
        if len(seq) > 1:
            if match.group() not in emojis:
                emojis.append(match.group())
    seen = set()
    result = []
    for e in emojis:
        if e not in seen:
            seen.add(e)
            result.append(e)
    return result


def _classify_emoji_positions(text: str) -> str:
    """Classify where emojis appear: start, middle, end (comma-separated)."""
    if not text:
        return ""
    matches = list(_EMOJI_RE.finditer(text))
    if not matches:
        return ""
    positions = set()
    text_len = len(text)
    third = text_len / 3
    for m in matches:
        pos = m.start()
        if pos < third:
            positions.add("start")
        elif pos > 2 * third:
            positions.add("end")
        else:
            positions.add("middle")
    order = ["start", "middle", "end"]
    return ", ".join(p for p in order if p in positions)


def _detect_capitalization(text: str) -> dict[str, Any]:
    """Detect capitalization style of a title."""
    latin_chars = _LATIN_RE.findall(text)
    if not latin_chars:
        return {
            "capitalization": "lowercase",
            "allCaps": False,
            "partialCaps": False,
            "capsWords": "",
        }
    upper = sum(1 for c in latin_chars if c.isupper())
    ratio = upper / len(latin_chars) if latin_chars else 0
    words = text.split()
    caps_words = [w for w in words if w.isascii() and w.isupper() and len(w) > 1]

    all_caps = ratio > 0.8
    partial_caps = not all_caps and len(caps_words) > 0

    if all_caps:
        style = "all-caps"
    elif partial_caps:
        style = "mixed"
    elif all(w[0].isupper() for w in words if w and w[0].isalpha()):
        style = "title-case"
    else:
        style = "lowercase"

    return {
        "capitalization": style,
        "allCaps": all_caps,
        "partialCaps": partial_caps,
        "capsWords": ", ".join(caps_words),
    }


def _detect_brackets(text: str) -> dict[str, Any]:
    """Detect bracket usage in title."""
    has_round = bool(_ROUND_BRACKET_RE.search(text))
    has_square = bool(_SQUARE_BRACKET_RE.search(text))
    has_curly = bool(_CURLY_BRACKET_RE.search(text))
    has_any = has_round or has_square or has_curly

    if has_round:
        bracket_type = "round"
        content = _ROUND_BRACKET_RE.findall(text)
    elif has_square:
        bracket_type = "square"
        content = _SQUARE_BRACKET_RE.findall(text)
    elif has_curly:
        bracket_type = "curly"
        content = _CURLY_BRACKET_RE.findall(text)
    else:
        bracket_type = "none"
        content = []

    return {
        "hasBrackets": has_any,
        "bracketType": bracket_type,
        "bracketContent": ", ".join(content) if content else "none",
    }


def _detect_special_chars(text: str) -> dict[str, Any]:
    """Detect special characters (non-alphanumeric, non-space, non-script chars)."""
    no_emoji = _EMOJI_RE.sub("", text)
    chars = set(_SPECIAL_CHAR_RE.findall(no_emoji))
    chars -= {
        ",",
        ".",
        "!",
        "?",
        "'",
        '"',
        "-",
        ":",
        ";",
        "|",
        "/",
        "(",
        ")",
        "[",
        "]",
        "{",
        "}",
        "#",
        "@",
        "&",
        "+",
        "=",
        "*",
        "।",
        "॥",
    }
    filtered = sorted(chars)
    return {
        "hasSpecialChars": len(filtered) > 0,
        "specialChars": ", ".join(filtered) if filtered else "",
    }


def _detect_punctuation(text: str) -> dict[str, Any]:
    """Detect ending punctuation type."""
    text = text.rstrip()
    if not text:
        return {
            "endsWithPunctuation": False,
            "punctuationType": "none",
            "hasExclamation": False,
            "hasQuestion": False,
        }
    last = text[-1]
    has_excl = "!" in text
    has_q = bool(_QUESTION_RE.search(text))
    ends_punct = last in ".!?。！？"
    if last in "!！":
        ptype = "exclamation"
    elif last in "?？":
        ptype = "question"
    elif last in ".。":
        ptype = "period"
    else:
        ptype = "none"
        ends_punct = False
    return {
        "endsWithPunctuation": ends_punct,
        "punctuationType": ptype,
        "hasExclamation": has_excl,
        "hasQuestion": has_q,
    }


def _is_one_of(host: str, domains: set[str]) -> bool:
    """Compare whole names: netflix.com ends with x.com, but it is not x.com."""
    return any(host == domain or host.endswith(f".{domain}") for domain in domains)


def _classify_url(url: str) -> dict[str, bool]:
    """Classify a URL into categories."""
    url_lower = url.lower()
    result = {
        "social": False,
        "affiliate": False,
        "youtube_video": False,
        "playlist": False,
        "website": False,
    }
    try:
        host = urlsplit(url_lower).hostname or ""
    except ValueError:
        host = ""

    if _is_one_of(host, _SOCIAL_DOMAINS):
        result["social"] = True
    elif _is_one_of(host, _AFFILIATE_DOMAINS):
        result["affiliate"] = True
    elif any(p in url_lower for p in _AFFILIATE_PATTERNS):
        result["affiliate"] = True
    elif _is_one_of(host, {"youtube.com", "youtu.be"}):
        if "playlist" in url_lower or "list=" in url_lower:
            result["playlist"] = True
        else:
            result["youtube_video"] = True
    else:
        result["website"] = True
    return result


def _detect_hashtag_position(description: str) -> str:
    """Detect where hashtags appear in description."""
    if not description:
        return "none"
    lines = description.strip().split("\n")
    total = len(lines)
    if total == 0:
        return "none"

    hashtag_lines = []
    for i, line in enumerate(lines):
        if _HASHTAG_RE.search(line):
            hashtag_lines.append(i)

    if not hashtag_lines:
        return "none"

    third = total / 3
    positions = set()
    for idx in hashtag_lines:
        if idx < third:
            positions.add("start")
        elif idx >= 2 * third:
            positions.add("end")
        else:
            positions.add("middle")

    if len(positions) >= 2:
        return "throughout"
    return positions.pop()


def _count_scripts(text: str) -> list[tuple[str, str, int]]:
    """Return (script, language, number of characters) for every script in the text."""
    counts = [(script, language, _count_chars(text, pattern)) for script, language, pattern in _SCRIPTS]
    known = sum(count for _script, _language, count in counts)
    letters = sum(1 for char in text if char.isalpha())
    if letters and not known:
        counts.append(("other", "other", letters))
    return [entry for entry in counts if entry[2]]


def extract_local_features(title: str, description: str) -> dict[str, Any]:
    """Extract all deterministic (non-LLM) features from title and description.

    Returns a nested dict matching the analysis document structure, ready
    to be deep-merged with Gemini's semantic analysis output.

    Args:
        title: Video title text
        description: Video description text (may be empty/None)

    Returns:
        Dict with keys: structure, language, hooks, formatting, descriptionAnalysis
    """
    title = title or ""
    description = description or ""

    return {
        "structure": _extract_title_structure(title),
        "language": _extract_title_language(title),
        "hooks": _extract_title_hooks(title),
        "formatting": _extract_title_formatting(title),
        "descriptionAnalysis": _extract_description_features(description),
    }


def _extract_title_structure(title: str) -> dict[str, Any]:
    """Extract deterministic structure fields from title."""
    separators = ["|", " - ", " – ", " — ", ":", " / "]
    sep_found = "none"
    segments = [title]
    for sep in separators:
        if sep in title:
            parts = title.split(sep)
            if len(parts) > 1:
                sep_found = sep.strip()
                segments = parts
                break

    letters = {script: count for script, _language, count in _count_scripts(title)}

    return {
        "segmentCount": len(segments),
        "separator": sep_found,
        "separatorConsistent": True,
        "characterCount": len(title),
        "characterCountNoSpaces": len(title.replace(" ", "")),
        "wordCount": len(title.split()),
        "teluguCharacterCount": letters.get("telugu", 0),
        "englishCharacterCount": letters.get("latin", 0),
    }


def _extract_title_language(title: str) -> dict[str, Any]:
    """Extract deterministic language fields from title."""
    counts = _count_scripts(title)
    total = sum(count for _script, _language, count in counts)
    scripts = [script for script, _language, _count in counts]
    shares = {language: count / total for _script, language, count in counts}
    by_share = sorted(shares, key=shares.get, reverse=True)

    return {
        "languages": list(shares) or ["none"],
        "primaryLanguage": by_share[0] if by_share else "none",
        "secondaryLanguage": by_share[1] if len(by_share) > 1 else "none",
        "scripts": scripts,
        "hasTeluguScript": "telugu" in scripts,
        "hasLatinScript": "latin" in scripts,
        "teluguRatio": round(shares.get("telugu", 0.0), 2),
        "englishRatio": round(shares.get("english", 0.0), 2),
    }


def _extract_title_hooks(title: str) -> dict[str, Any]:
    """Extract deterministic hook fields from title."""
    is_question = bool(_QUESTION_RE.search(title))
    numbers = _NUMBER_RE.findall(title)
    return {
        "isQuestion": is_question,
        "hasNumber": len(numbers) > 0,
        "numbers": ", ".join(numbers) if numbers else "",
    }


def _extract_title_formatting(title: str) -> dict[str, Any]:
    """Extract all formatting fields from title."""
    emojis = _extract_emojis(title)
    emoji_positions = _classify_emoji_positions(title)

    caps = _detect_capitalization(title)
    brackets = _detect_brackets(title)
    special = _detect_special_chars(title)
    punct = _detect_punctuation(title)

    years = _YEAR_RE.findall(title)
    hashtags = _HASHTAG_RE.findall(title)

    result = {
        "hasEmoji": len(emojis) > 0,
        "emojiList": ", ".join(emojis) if emojis else "",
        "emojiPositions": emoji_positions,
        "hasYear": len(years) > 0,
        "year": years[0] if years else "none",
        "hasHashtag": len(hashtags) > 0,
        "hashtags": ", ".join(hashtags) if hashtags else "",
    }
    result.update(caps)
    result.update(brackets)
    result.update(special)
    result.update(punct)
    return result


def _extract_description_features(description: str) -> dict[str, Any]:
    """Extract all deterministic description features."""
    if not description.strip():
        return {
            "structure": {"length": 0, "lineCount": 0},
            "timestamps": {"hasTimestamps": False, "timestampCount": 0},
            "hashtags": {"count": 0, "position": "none"},
            "ctas": {
                "hasSubscribeCTA": False,
                "hasLikeCTA": False,
                "hasCommentCTA": False,
            },
            "links": {
                "hasSocialMediaLinks": False,
                "hasAffiliateLinks": False,
                "hasOtherVideoLinks": False,
                "hasPlaylistLinks": False,
                "hasWebsiteLink": False,
                "totalLinkCount": 0,
            },
            "monetization": {
                "hasSponsorMention": False,
                "hasDisclosure": False,
                "hasDiscountCode": False,
                "hasMerchLink": False,
                "hasDonationLink": False,
            },
        }

    lines = description.split("\n")
    timestamps = _TIMESTAMP_RE.findall(description)
    hashtags = _HASHTAG_RE.findall(description)
    urls = _URL_RE.findall(description)

    has_social = False
    has_affiliate = False
    has_video = False
    has_playlist = False
    has_website = False
    for url in urls:
        cat = _classify_url(url)
        has_social = has_social or cat["social"]
        has_affiliate = has_affiliate or cat["affiliate"]
        has_video = has_video or cat["youtube_video"]
        has_playlist = has_playlist or cat["playlist"]
        has_website = has_website or cat["website"]

    return {
        "structure": {
            "length": len(description),
            "lineCount": len(lines),
        },
        "timestamps": {
            "hasTimestamps": len(timestamps) > 0,
            "timestampCount": len(timestamps),
        },
        "hashtags": {
            "count": len(hashtags),
            "position": _detect_hashtag_position(description),
        },
        "ctas": {
            "hasSubscribeCTA": bool(_SUBSCRIBE_RE.search(description)),
            "hasLikeCTA": bool(_LIKE_RE.search(description)),
            "hasCommentCTA": bool(_COMMENT_RE.search(description)),
        },
        "links": {
            "hasSocialMediaLinks": has_social,
            "hasAffiliateLinks": has_affiliate,
            "hasOtherVideoLinks": has_video,
            "hasPlaylistLinks": has_playlist,
            "hasWebsiteLink": has_website,
            "totalLinkCount": len(urls),
        },
        "monetization": {
            "hasSponsorMention": bool(_SPONSOR_RE.search(description)),
            "hasDisclosure": bool(_DISCLOSURE_RE.search(description)),
            "hasDiscountCode": bool(_DISCOUNT_RE.search(_OTHER_CODE_RE.sub("", description))),
            "hasMerchLink": bool(_MERCH_RE.search(description)),
            "hasDonationLink": bool(_DONATION_RE.search(description)),
        },
    }


def deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    """Deep merge overlay dict into base dict. Overlay values win for conflicts.

    For nested dicts, merges recursively. For non-dict values, overlay wins.
    Neither input dict is modified; returns a new dict.

    Args:
        base: Base dictionary (e.g., Gemini output)
        overlay: Overlay dictionary (e.g., local features)

    Returns:
        New merged dictionary
    """
    result = dict(base)
    for key, value in overlay.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result
