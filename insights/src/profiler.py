"""Feature profiler for computing content-type performance profiles.

Compares feature distributions between all videos and top 10% performers
within each content type. Output is raw data (counts, percentages, averages)
without interpretation — the recommender's LLM handles interpretation.
"""

import math
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any

import numpy as np
from scipy.stats import fisher_exact

from shared.allowed_values import split_words

SKIP_FIELDS = {
    "analyzedAt",
    "modelUsed",
    "analysisVersion",
    "rawTitle",
    "hasDescription",
    "inputMetadata",
}

MAX_CATEGORICAL_VALUES = 20

MIN_VIDEOS_PER_TYPE = 30

MIN_VIDEOS_FOR_TIMING = 5

# Max bytes for a Firestore field name (limit is 1500 for full path)
_MAX_KEY_BYTES = 200


def _safe_key(key: str) -> str:
    """Truncate a string used as a Firestore field key to stay within path limits."""
    if len(key.encode("utf-8")) <= _MAX_KEY_BYTES:
        return key
    truncated = key
    while len(truncated.encode("utf-8")) > _MAX_KEY_BYTES - 3:
        truncated = truncated[:-1]
    return truncated + "..."


def compute_confidence(sample_size: int) -> str:
    """Classify statistical confidence based on sample size.

    Profiles pass the size of the smaller group, the top 10%, because that group limits how much a
    comparison can show: a 30-video content type has only about 3 top videos.

    Returns:
        'low' (<10), 'medium' (10-50), 'high' (50+)
    """
    if sample_size < 10:
        return "low"
    if sample_size < 50:
        return "medium"
    return "high"


def _differs_from_rest(
    rest_hits: int, all_count: int, top_hits: int, top_count: int, alpha: float = 0.05, min_difference: float = 0.05
) -> bool:
    rest_count = all_count - top_count
    if top_count <= 0 or rest_count <= 0:
        return False
    rest_hits = min(max(rest_hits, 0), rest_count)
    all_rate = (rest_hits + top_hits) / all_count
    if abs(top_hits / top_count - all_rate) <= min_difference:
        return False
    _, p_value = fisher_exact([[top_hits, top_count - top_hits], [rest_hits, rest_count - rest_hits]])
    return bool(p_value < alpha)


def compute_recency_weight(published_at: str | datetime, half_life_days: float = 365.0) -> float:
    """Compute exponential decay weight based on publish date.

    Args:
        published_at: ISO 8601 date string or Firestore datetime.
        half_life_days: Days for the weight to halve (default 365).

    Returns:
        Weight between 0 and 1 (1.0 = just published, 0.5 = one half-life ago).
    """
    try:
        if isinstance(published_at, datetime):
            pub_date = published_at
        elif isinstance(published_at, str):
            dt_str = published_at.replace("Z", "+00:00")
            pub_date = datetime.fromisoformat(dt_str)
        else:
            return 1.0

        if pub_date.tzinfo is None:
            pub_date = pub_date.replace(tzinfo=UTC)

        now = datetime.now(UTC)
        days_ago = (now - pub_date).total_seconds() / 86400.0
        if days_ago < 0:
            days_ago = 0

        return math.exp(-math.log(2) * days_ago / half_life_days)
    except (ValueError, TypeError):
        return 1.0


def compute_feature_profile(
    all_analyses: list[dict],
    top_analyses: list[dict],
    all_weights: list[float] | None = None,
    top_weights: list[float] | None = None,
) -> dict[str, Any]:
    """
    Compare feature distributions between all and top performing videos.

    Automatically detects feature types (boolean, categorical, numeric, list)
    and computes appropriate statistics for each.

    Args:
        all_analyses: Analysis dicts from all videos in the group.
        top_analyses: Analysis dicts from top 10% performers.
        all_weights: Optional recency weights for all_analyses (same length).
        top_weights: Optional recency weights for top_analyses (same length).

    Returns:
        Nested dict mirroring the analysis structure with all vs top10 stats.
    """
    all_values = _collect_values(all_analyses)
    top_values = _collect_values(top_analyses)

    all_path_weights = None
    top_path_weights = None
    if all_weights is not None:
        all_path_weights = _collect_weights(all_analyses, all_weights)
    if top_weights is not None:
        top_path_weights = _collect_weights(top_analyses, top_weights)

    profile = {}
    for path, values in all_values.items():
        top_vals = top_values.get(path, [])

        if not values:
            continue

        a_weights = all_path_weights.get(path) if all_path_weights else None
        t_weights = top_path_weights.get(path) if top_path_weights else None

        stat = _compute_stats(values, top_vals, a_weights, t_weights)
        if stat is not None:
            _set_nested(profile, path, stat)

    return profile


def compute_timing_profile(videos: list[dict], get_vps, age_scores: list[float] | None = None) -> dict[str, Any]:
    """
    Compute posting time patterns for a group of videos.

    Args:
        videos: List of video data dicts.
        get_vps: Function to extract viewsPerSubscriber from a video dict.
        age_scores: Optional score per video from age_adjusted_scores(): the logarithm of its result
            divided by that of a typical video of the same age.

    Returns:
        Dict with bestDays, bestHours and bestSlots (day and hour together), best first. "performance" is
        the result compared with a typical video of this group, where 1.0 is typical. It is what to
        compare: avgViewsPerSubscriber is higher for older videos whatever the day was.
    """
    measured = []
    for i, video_data in enumerate(videos):
        vps = get_vps(video_data)
        if vps > 0:
            calculated = video_data["video"].get("calculated", {})
            score = age_scores[i] if age_scores is not None else None
            measured.append((calculated.get("publishDayOfWeek") or None, calculated.get("publishHourIST"), vps, score))

    average = float(np.mean([vps for _, _, vps, _ in measured])) if measured else 0.0

    def _summarize(group_key) -> list[dict]:
        groups = defaultdict(list)
        for day, hour, vps, score in measured:
            key = group_key(day, hour)
            if None not in key.values():
                groups[tuple(key.items())].append((vps, score))
        entries = []
        for key, results in groups.items():
            if len(results) < MIN_VIDEOS_FOR_TIMING:
                continue
            mean_vps = float(np.mean([vps for vps, _ in results]))
            if age_scores is not None:
                performance = math.exp(float(np.mean([score for _, score in results])))
            else:
                performance = mean_vps / average
            entries.append(
                {
                    **dict(key),
                    "avgViewsPerSubscriber": round(mean_vps, 2),
                    "performance": round(performance, 3),
                    "videoCount": len(results),
                }
            )
        return sorted(entries, key=lambda entry: entry["performance"], reverse=True)

    return {
        "bestDays": _summarize(lambda day, hour: {"day": day}),
        "bestHours": _summarize(lambda day, hour: {"hour": hour}),
        "bestSlots": _summarize(lambda day, hour: {"day": day, "hour": hour}),
    }


def compute_feature_correlations(
    all_analyses: list[dict], top_analyses: list[dict], top_n_features: int = 20, top_n_pairs: int = 10
) -> list[dict[str, Any]]:
    """Compute pairwise boolean co-occurrence for top-performing features.

    Finds the boolean features with the highest lift (top10_rate / all_rate),
    then computes pairwise co-occurrence rates among them.

    Args:
        all_analyses: Analysis dicts from all videos.
        top_analyses: Analysis dicts from top 10% performers.
        top_n_features: Number of top boolean features to consider.
        top_n_pairs: Number of top co-occurrence pairs to return.

    Returns:
        List of {pair: [feat1, feat2], coOccurrence: {all, top10}, lift}.
    """
    all_values = _collect_values(all_analyses)
    top_values = _collect_values(top_analyses)

    bool_lifts = []
    for path, values in all_values.items():
        clean = [v for v in values if isinstance(v, bool)]
        if len(clean) < 10:
            continue

        all_rate = sum(1 for v in clean if v) / len(clean)
        if all_rate < 0.01:
            continue

        top_clean = [v for v in top_values.get(path, []) if isinstance(v, bool)]
        if not top_clean:
            continue

        top_rate = sum(1 for v in top_clean if v) / len(top_clean)
        lift = top_rate / all_rate if all_rate > 0 else 0
        bool_lifts.append((path, lift, all_rate, top_rate))

    bool_lifts.sort(key=lambda x: x[1], reverse=True)
    top_features = [item[0] for item in bool_lifts[:top_n_features]]

    if len(top_features) < 2:
        return []

    def _get_bool_vectors(analyses, features):
        vectors = []
        for analysis in analyses:
            vals = _collect_values([analysis])
            vec = {}
            for feat in features:
                v = vals.get(feat, [None])
                vec[feat] = v[0] if v and isinstance(v[0], bool) else False
            vectors.append(vec)
        return vectors

    all_vectors = _get_bool_vectors(all_analyses, top_features)
    top_vectors = _get_bool_vectors(top_analyses, top_features)

    pairs = []
    for i in range(len(top_features)):
        for j in range(i + 1, len(top_features)):
            f1, f2 = top_features[i], top_features[j]

            all_co = sum(1 for v in all_vectors if v[f1] and v[f2])
            all_rate = all_co / len(all_vectors) if all_vectors else 0

            top_co = sum(1 for v in top_vectors if v[f1] and v[f2])
            top_rate = top_co / len(top_vectors) if top_vectors else 0

            lift = top_rate / all_rate if all_rate > 0.01 else 0

            pairs.append(
                {
                    "pair": [f1, f2],
                    "coOccurrence": {
                        "all": round(all_rate, 3),
                        "top10": round(top_rate, 3),
                    },
                    "lift": round(lift, 2),
                }
            )

    pairs.sort(key=lambda x: x["lift"], reverse=True)
    return pairs[:top_n_pairs]


def _collect_values(analyses: list[dict]) -> dict[str, list]:
    """Collect all values per dot-path key across analyses."""
    collected = defaultdict(list)
    for analysis in analyses:
        _traverse(analysis, "", collected)
    return collected


def _collect_weights(analyses: list[dict], weights: list[float]) -> dict[str, list[float]]:
    """Collect weights aligned to each dot-path key.

    For each analysis, we record the corresponding weight for every
    leaf value that analysis contributes.
    """
    path_weights = defaultdict(list)
    for analysis, weight in zip(analyses, weights, strict=False):
        paths = _collect_values([analysis]).keys()
        for path in paths:
            path_weights[path].append(weight)
    return path_weights


def _traverse(obj: Any, prefix: str, collected: dict[str, list]):
    """Recursively traverse analysis dict and collect leaf values."""
    if prefix == "hooks.powerWords" and isinstance(obj, (str, list)):
        obj = list(dict.fromkeys(word.casefold() for word in split_words(obj)))
    if isinstance(obj, dict):
        for key, value in obj.items():
            if not key or key in SKIP_FIELDS:
                continue
            path = f"{prefix}.{key}" if prefix else key
            _traverse(value, path, collected)
    elif isinstance(obj, list):
        collected[prefix].append(obj)
    else:
        collected[prefix].append(obj)


def _compute_stats(
    all_values: list,
    top_values: list,
    all_weights: list[float] | None = None,
    top_weights: list[float] | None = None,
) -> dict | None:
    """Compute appropriate stats based on detected value type."""
    all_clean = [v for v in all_values if v is not None]
    top_clean = [v for v in top_values if v is not None]

    if all_weights is not None:
        all_w_clean = [w for v, w in zip(all_values, all_weights, strict=False) if v is not None]
    else:
        all_w_clean = None
    if top_weights is not None:
        top_w_clean = [w for v, w in zip(top_values, top_weights, strict=False) if v is not None]
    else:
        top_w_clean = None

    if not all_clean:
        return None

    if any(isinstance(v, list) for v in all_clean):
        # Older analyses have a list where newer ones have a comma-separated text.
        all_clean = [v if isinstance(v, list) else split_words(v) for v in all_clean]
        top_clean = [v if isinstance(v, list) else split_words(v) for v in top_clean]

    sample = all_clean[0]

    if isinstance(sample, bool):
        return _bool_stats(all_clean, top_clean)
    if isinstance(sample, (int, float)):
        return _numeric_stats(all_clean, top_clean, all_w_clean, top_w_clean)
    if isinstance(sample, str):
        return _categorical_stats(all_clean, top_clean)
    if isinstance(sample, list):
        return _list_stats(all_clean, top_clean)

    return None


def _bool_stats(all_vals: list[bool], top_vals: list[bool]) -> dict:
    """Boolean feature: rate of True in all vs top 10%."""
    all_hits = sum(1 for v in all_vals if v)
    top_hits = sum(1 for v in top_vals if v)
    return {
        "all": round(all_hits / len(all_vals), 3) if all_vals else 0,
        "top10": round(top_hits / len(top_vals), 3) if top_vals else 0,
        "confidence": compute_confidence(len(top_vals)),
        "significant": _differs_from_rest(all_hits - top_hits, len(all_vals), top_hits, len(top_vals)),
    }


def _numeric_stats(
    all_vals: list, top_vals: list, all_weights: list[float] | None = None, top_weights: list[float] | None = None
) -> dict:
    """Numeric feature: average in all vs top 10%."""
    if all_weights and len(all_weights) == len(all_vals):
        all_avg = float(np.average(all_vals, weights=all_weights))
    else:
        all_avg = float(np.mean(all_vals)) if all_vals else 0

    if top_weights and len(top_weights) == len(top_vals) and top_vals:
        top_avg = float(np.average(top_vals, weights=top_weights))
    else:
        top_avg = float(np.mean(top_vals)) if top_vals else 0

    return {
        "all_avg": round(all_avg, 2),
        "top10_avg": round(top_avg, 2),
        "confidence": compute_confidence(len(top_vals)),
    }


def _categorical_stats(all_vals: list[str], top_vals: list[str]) -> dict | None:
    """Categorical feature: value distribution in all vs top 10%.

    Skips fields with too many unique values (free text).
    """
    unique = set(all_vals)
    if len(unique) > MAX_CATEGORICAL_VALUES:
        return None

    all_total = len(all_vals)
    top_total = len(top_vals)
    all_counter = Counter(all_vals)
    top_counter = Counter(top_vals)

    all_dist = {_safe_key(k): round(v / all_total, 3) for k, v in all_counter.items() if k}
    top_dist = {_safe_key(k): round(v / top_total, 3) for k, v in top_counter.items() if k} if top_total > 0 else {}

    return {
        "all": all_dist,
        "top10": top_dist,
        "confidence": compute_confidence(top_total),
        "significantValues": sorted(
            _safe_key(k)
            for k, v in all_counter.items()
            if k and _differs_from_rest(v - top_counter[k], all_total, top_counter[k], top_total)
        ),
    }


def _list_stats(all_vals: list[list], top_vals: list[list]) -> dict:
    """List feature: average length + the share of videos that have each string item."""
    all_avg_len = float(np.mean([len(v) for v in all_vals])) if all_vals else 0
    top_avg_len = float(np.mean([len(v) for v in top_vals])) if top_vals else 0

    result = {
        "all_avg_count": round(all_avg_len, 2),
        "top10_avg_count": round(top_avg_len, 2),
        "confidence": compute_confidence(len(top_vals)),
    }

    all_counter = _count_videos_per_item(all_vals)

    if all_counter:
        all_total = len(all_vals)
        top_total = len(top_vals)
        top_counter = _count_videos_per_item(top_vals)

        items = {}
        for item, count in all_counter.most_common(15):
            if not item:
                continue  # Skip empty strings — invalid as Firestore keys
            top_count = top_counter[item]
            items[_safe_key(item)] = {
                "all": round(count / all_total, 3),
                "top10": round(top_count / top_total, 3) if top_total > 0 else 0,
                "videoCount": count,
                "significant": _differs_from_rest(count - top_count, all_total, top_count, top_total),
            }
        result["topItems"] = items

    return result


def _count_videos_per_item(lists: list[list]) -> Counter:
    """In how many videos each string item appears. A word used twice in one title counts once."""
    return Counter(item for items in lists for item in dict.fromkeys(items) if isinstance(item, str))


def _get_nested(d: dict, path: str) -> Any:
    """Get a value from a nested dict using dot-path notation."""
    keys = path.split(".")
    current = d
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    return current


def _set_nested(d: dict, path: str, value: Any):
    """Set a value in a nested dict using dot-path notation."""
    keys = path.split(".")
    current = d
    for key in keys[:-1]:
        if key not in current:
            current[key] = {}
        elif not isinstance(current[key], dict):
            return
        current = current[key]
    current[keys[-1]] = value
