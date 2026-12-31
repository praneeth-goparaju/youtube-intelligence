"""Recommender bridge — transforms profiled insights into the format Phase 4 expects.

The recommender (functions/) reads from:
  - insights/thumbnails  → ThumbnailInsights
  - insights/titles      → TitleInsights
  - insights/timing      → TimingInsights
  - insights/contentGaps → ContentGapInsights (flat format)

This module converts per-content-type profiles into those 4 documents.
"""

from collections import defaultdict
from datetime import UTC, datetime

from .profiler import _get_nested

MIN_BASE_RATE = 0.01
LIFT_WHEN_BASE_RATE_IS_ZERO = 2.0
# There are 168 slots in a week, so a slot with few videos would often win by chance.
MIN_VIDEOS_PER_SLOT = 20

THUMBNAIL_SECTION_MAP = {
    "humanPresence": "humanPresence",
    "food": "food",
    "colors": "colors",
    "textElements": "text",
    "composition": "composition",
    "scene": "composition",
    "graphics": "composition",
    "branding": "composition",
    "psychology": "composition",
    "technicalQuality": "composition",
}


def generate_recommender_documents(
    profiles: dict[str, dict],
    content_gaps: dict | None,
) -> dict[str, dict]:
    """Generate the 4 documents the recommender expects.

    Args:
        profiles: Dict of content_type -> profile data from generate_content_type_profile().
        content_gaps: The gap_report from GapAnalyzer, or None.

    Returns:
        Dict with keys 'thumbnails', 'titles', 'timing', and optionally 'contentGaps'.
    """
    timestamp = datetime.now(UTC).isoformat()
    total_videos = sum(p.get("summary", {}).get("totalVideos", 0) for p in profiles.values())

    docs = {}

    if total_videos > 0:
        docs["thumbnails"] = _build_thumbnail_insights(profiles, timestamp, total_videos)
        docs["titles"] = _build_title_insights(profiles, timestamp, total_videos)
        docs["timing"] = _build_timing_insights(profiles, timestamp, total_videos)

    if content_gaps:
        docs["contentGaps"] = _build_content_gap_insights(content_gaps, timestamp)

    return docs


def _build_thumbnail_insights(
    profiles: dict[str, dict],
    timestamp: str,
    total_videos: int,
) -> dict:
    """Build ThumbnailInsights document.

    Aggregates boolean thumbnail features across all content types,
    computes lift (top10_rate / all_rate), and groups into categories.

    Returns:
        {generatedAt, basedOnVideos, topPerformingElements: {category: [{element, lift}]},
         worstPerformingElements: [{element, lift}]}
    """
    feature_lifts: defaultdict[str, list[tuple[float, int, bool]]] = defaultdict(list)

    for profile in profiles.values():
        thumb = profile.get("thumbnail", {})
        features = thumb.get("features", {})
        sample = thumb.get("sampleSize", {})
        all_count = sample.get("all", 0)

        _collect_bool_lifts(features, "", feature_lifts, all_count)

    aggregated = {}
    for path, entries in feature_lifts.items():
        total_sample = sum(e[1] for e in entries)
        if total_sample == 0:
            continue
        if any(e[1] < 10 for e in entries):
            valid = [e for e in entries if e[1] >= 10]
            if not valid:
                continue
            entries = valid
            total_sample = sum(e[1] for e in entries)

        if not any(e[2] for e in entries):
            continue

        weighted_lift = sum(e[0] * e[1] for e in entries) / total_sample
        aggregated[path] = {
            "lift": round(weighted_lift, 2),
            "sampleSize": total_sample,
        }

    categories = defaultdict(list)
    worst = []

    for path, info in aggregated.items():
        category = _get_thumbnail_category(path)
        element = {
            "element": path,
            "lift": info["lift"],
            "sampleSize": info["sampleSize"],
        }

        if info["lift"] >= 1.0:
            categories[category].append(element)
        elif info["lift"] < 0.7:
            worst.append({**element, "avoid": True})

    top_performing = {}
    for category, elements in categories.items():
        elements.sort(key=lambda x: x["lift"], reverse=True)
        top_performing[category] = elements[:10]

    worst.sort(key=lambda x: x["lift"])

    return {
        "generatedAt": timestamp,
        "basedOnVideos": total_videos,
        "topPerformingElements": top_performing,
        "worstPerformingElements": worst[:10],
    }


def _collect_bool_lifts(
    features: dict,
    prefix: str,
    result: dict,
    sample_size: int,
):
    """Recursively collect boolean feature lifts from a features dict."""
    for key, value in features.items():
        path = f"{prefix}.{key}" if prefix else key

        if isinstance(value, dict):
            if (
                "all" in value
                and "top10" in value
                and isinstance(value.get("all"), (int, float))
                and isinstance(value.get("top10"), (int, float))
            ):
                confidence = value.get("confidence", "medium")
                if confidence == "low":
                    continue

                all_rate = value["all"]
                top_rate = value["top10"]

                if all_rate > MIN_BASE_RATE:
                    lift = top_rate / all_rate
                elif top_rate > 0:
                    lift = LIFT_WHEN_BASE_RATE_IS_ZERO
                else:
                    continue

                result[path].append((lift, sample_size, value.get("significant") is True))
            elif "topItems" not in value:  # Items of a list are values, not elements of a thumbnail.
                _collect_bool_lifts(value, path, result, sample_size)


def _get_thumbnail_category(feature_path: str) -> str:
    """Map a dot-path feature to a recommender thumbnail category."""
    top_section = feature_path.split(".")[0]
    return THUMBNAIL_SECTION_MAP.get(top_section, "composition")


class _Shares:
    """How often values appear in all videos and in the top 10%, added up over the content types."""

    def __init__(self):
        self._data = defaultdict(
            lambda: {"all": 0.0, "top10": 0.0, "all_total": 0, "top10_total": 0, "significant": False}
        )

    def add(self, value: str, all_rate: float, top_rate: float, significant: bool, all_count: int, top_count: int):
        """Add one value of one content type."""
        data = self._data[value]
        data["all"] += all_rate * all_count
        data["top10"] += top_rate * top_count
        data["all_total"] += all_count
        data["top10_total"] += top_count
        data["significant"] = data["significant"] or significant

    def more_common_in_top(self) -> list[tuple[str, float, int]]:
        """(value, lift, number of videos) for values that top videos use more often, beyond chance."""
        found = []
        for value, data in self._data.items():
            if not data["significant"] or not data["all_total"] or not data["top10_total"]:
                continue
            all_rate = data["all"] / data["all_total"]
            lift = (data["top10"] / data["top10_total"]) / all_rate if all_rate > MIN_BASE_RATE else 0
            if lift > 1.0:
                found.append((value, round(lift, 2), round(data["all"])))
        return sorted(found, key=lambda item: item[1], reverse=True)


def _build_title_insights(
    profiles: dict[str, dict],
    timestamp: str,
    total_videos: int,
) -> dict:
    """Build TitleInsights document.

    Extracts winning patterns, power words, optimal length, and language mix
    from profiled title features across all content types.

    Returns:
        {generatedAt, basedOnVideos, winningPatterns, powerWords,
         optimalLength, optimalLanguageMix}
    """
    pattern_profiles = []
    all_patterns = _Shares()
    all_char_counts = {"all": [], "top10": []}
    all_word_counts = {"all": [], "top10": []}
    all_telugu_ratios = {"all": [], "top10": []}
    all_power_words = _Shares()

    for profile in profiles.values():
        title = profile.get("title", {})
        features = title.get("features", {})
        sample = title.get("sampleSize", {})
        all_count = sample.get("all", 0)
        top_count = sample.get("top10", 0)

        # structure.pattern is free text. Only analyses from before patternType existed need it.
        pattern_stats = _get_nested(features, "structure.patternType") or _get_nested(features, "structure.pattern")
        if pattern_stats and isinstance(pattern_stats.get("all"), dict) and pattern_stats.get("confidence") != "low":
            pattern_profiles.append((pattern_stats, all_count, top_count))

        char_stats = _get_nested(features, "structure.characterCount")
        if char_stats:
            if "all_avg" in char_stats:
                all_char_counts["all"].append((char_stats["all_avg"], all_count))
            if "top10_avg" in char_stats:
                all_char_counts["top10"].append((char_stats["top10_avg"], top_count))

        word_stats = _get_nested(features, "structure.wordCount")
        if word_stats:
            if "all_avg" in word_stats:
                all_word_counts["all"].append((word_stats["all_avg"], all_count))
            if "top10_avg" in word_stats:
                all_word_counts["top10"].append((word_stats["top10_avg"], top_count))

        telugu_stats = _get_nested(features, "language.teluguRatio")
        if telugu_stats:
            if "all_avg" in telugu_stats:
                all_telugu_ratios["all"].append((telugu_stats["all_avg"], all_count))
            if "top10_avg" in telugu_stats:
                all_telugu_ratios["top10"].append((telugu_stats["top10_avg"], top_count))

        pw_stats = _get_nested(features, "hooks.powerWords")
        if pw_stats and "topItems" in pw_stats and pw_stats.get("confidence") != "low":
            # Only the 15 most common words of a type are stored, so a word that is missing in one type may
            # still be used there. Each word is compared within the types that list it.
            for word, rates in pw_stats["topItems"].items():
                all_power_words.add(
                    word,
                    rates.get("all", 0),
                    rates.get("top10", 0),
                    rates.get("significant") is True,
                    all_count,
                    top_count,
                )

    # A pattern that one type never uses counts there with a share of 0, so both rates cover the same videos.
    for pattern in sorted({pattern for stats, _, _ in pattern_profiles for pattern in stats["all"]}):
        for stats, all_count, top_count in pattern_profiles:
            all_patterns.add(
                pattern,
                stats["all"].get(pattern, 0),
                stats.get("top10", {}).get(pattern, 0),
                pattern in stats.get("significantValues", []),
                all_count,
                top_count,
            )

    winning_patterns = [
        {"pattern": pattern, "lift": lift, "sampleSize": video_count, "examples": []}
        for pattern, lift, video_count in all_patterns.more_common_in_top()
    ]
    power_words_list = [
        {"word": word, "multiplier": lift, "sampleSize": video_count}
        for word, lift, video_count in all_power_words.more_common_in_top()
    ]

    optimal_length = None
    char_all = _weighted_avg(all_char_counts["all"])
    char_top = _weighted_avg(all_char_counts["top10"])
    word_all = _weighted_avg(all_word_counts["all"])
    word_top = _weighted_avg(all_word_counts["top10"])

    if char_all > 0 or char_top > 0:
        optimal_length = {
            "characters": {
                "min": round(char_top * 0.7, 0),
                "max": round(char_top * 1.3, 0),
                "sweetSpot": round(char_top, 0),
            },
            "words": {
                "min": round(word_top * 0.7, 0),
                "max": round(word_top * 1.3, 0),
                "sweetSpot": round(word_top, 0),
            },
        }

    optimal_language_mix = None
    telugu_all = _weighted_avg(all_telugu_ratios["all"])
    telugu_top = _weighted_avg(all_telugu_ratios["top10"])

    if telugu_top > 0 or telugu_all > 0:
        optimal_language_mix = {
            "teluguRatio": {
                "min": round(max(0, telugu_top - 0.15), 2),
                "max": round(min(1, telugu_top + 0.15), 2),
                "sweetSpot": round(telugu_top, 2),
            },
        }

    result = {
        "generatedAt": timestamp,
        "basedOnVideos": total_videos,
    }

    if winning_patterns:
        result["winningPatterns"] = winning_patterns[:15]

    if power_words_list:
        high_impact = [pw for pw in power_words_list if pw["multiplier"] >= 1.5]
        medium_impact = [pw for pw in power_words_list if 1.0 < pw["multiplier"] < 1.5]
        result["powerWords"] = {}
        if high_impact:
            result["powerWords"]["highImpact"] = high_impact[:10]
        if medium_impact:
            result["powerWords"]["mediumImpact"] = medium_impact[:10]

    if optimal_length:
        result["optimalLength"] = optimal_length

    if optimal_language_mix:
        result["optimalLanguageMix"] = optimal_language_mix

    return result


def _build_timing_insights(
    profiles: dict[str, dict],
    timestamp: str,
    total_videos: int,
) -> dict:
    """Build TimingInsights document.

    Adds up the posting times of all content types, weighted by video count. A multiplier compares with
    the average of all measured videos.

    Returns:
        {generatedAt, basedOnVideos, bestTimes: {byDayOfWeek, byHourIST, optimal}}
        optimal is the best day and hour together, or empty when no such slot has enough videos. The best
        day and the best hour are separate findings, so their multipliers must not be combined.
    """
    by_day = _combine_timing(profiles, "bestDays")
    by_hour = [{**entry, "label": _get_hour_label(entry["hour"])} for entry in _combine_timing(profiles, "bestHours")]

    slots = [slot for slot in _combine_timing(profiles, "bestSlots") if slot["videoCount"] >= MIN_VIDEOS_PER_SLOT]
    optimal = {}
    if slots:
        optimal = {
            "day": slots[0]["day"],
            "hourIST": slots[0]["hour"],
            "multiplier": slots[0]["multiplier"],
            "videoCount": slots[0]["videoCount"],
            "description": _get_hour_label(slots[0]["hour"]),
        }

    return {
        "generatedAt": timestamp,
        "basedOnVideos": total_videos,
        "bestTimes": {
            "byDayOfWeek": by_day,
            "byHourIST": by_hour,
            "optimal": optimal,
        },
    }


def _combine_timing(profiles: dict[str, dict], section: str) -> list[dict]:
    """Add up one timing list over all content types and return it with multipliers, best first."""
    combined = {}
    for profile in profiles.values():
        type_average = profile.get("summary", {}).get("avgViewsPerSubscriber") or 1.0
        for entry in profile.get("timing", {}).get(section, []):
            key = {name: entry[name] for name in ("day", "hour") if name in entry}
            count = entry["videoCount"]
            average = entry["avgViewsPerSubscriber"]
            # Profiles saved before "performance" existed only have the average.
            performance = entry.get("performance", average / type_average)
            total = combined.setdefault(tuple(key.values()), {**key, "views": 0.0, "performance": 0.0, "count": 0})
            total["views"] += average * count
            total["performance"] += performance * count
            total["count"] += count

    all_videos = sum(total["count"] for total in combined.values())
    overall = sum(total["performance"] for total in combined.values()) / all_videos if all_videos else 0

    entries = []
    for total in combined.values():
        count = total.pop("count")
        views = total.pop("views")
        performance = total.pop("performance") / count
        entries.append(
            {
                **total,
                "avgViewsPerSubscriber": round(views / count, 2),
                "multiplier": round(performance / overall, 2) if overall > 0 else 1.0,
                "videoCount": count,
            }
        )
    return sorted(entries, key=lambda entry: entry["multiplier"], reverse=True)


def _build_content_gap_insights(
    content_gaps: dict,
    timestamp: str,
) -> dict:
    """Build ContentGapInsights document (flat format for recommender).

    Flattens: contentGaps.highOpportunity → root highOpportunity
    Puts the opportunity scores on a scale from 1 to 100, where 100 is the best topic found.
    Ensures saturated topics have {topic, competition} structure.
    """
    gaps = content_gaps.get("contentGaps", content_gaps)
    best_score = max((opp.get("opportunityScore", 0) for opp in gaps.get("highOpportunity", [])), default=0)

    high_opp = []
    for opp in gaps.get("highOpportunity", []):
        high_opp.append(
            {
                **{key: value for key, value in opp.items() if key != "avgViews"},
                "topic": opp.get("topic", ""),
                "avgViewsPerSubscriber": opp.get("avgViewsPerSubscriber", opp.get("avgViews", 0)),
                "videoCount": opp.get("videoCount", 0),
                "opportunityScore": max(1, round(100 * opp.get("opportunityScore", 0) / best_score))
                if best_score
                else 1,
            }
        )

    saturated = []
    for topic in gaps.get("saturatedTopics", []):
        content_share = topic.get("contentShare", 0)
        saturated.append(
            {
                **{key: value for key, value in topic.items() if key != "opportunityScore"},
                "topic": topic.get("topic", ""),
                "competition": topic.get("competition", "high" if content_share > 20 else "medium"),
            }
        )

    result = {**content_gaps, **gaps}
    result.pop("contentGaps", None)
    return {
        **result,
        "generatedAt": timestamp,
        "highOpportunity": high_opp,
        "saturatedTopics": saturated,
    }


def _weighted_avg(entries: list[tuple]) -> float:
    """Compute weighted average from (value, weight) tuples."""
    if not entries:
        return 0.0
    total_weight = sum(w for _, w in entries)
    if total_weight == 0:
        return 0.0
    return sum(v * w for v, w in entries) / total_weight


def _get_hour_label(hour: int) -> str:
    """Get time-of-day label for an hour (IST)."""
    if 6 <= hour <= 11:
        return "Morning"
    if 12 <= hour <= 16:
        return "Afternoon"
    if 17 <= hour <= 21:
        return "Evening"
    return "Night"
