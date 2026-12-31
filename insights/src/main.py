"""Main entry point for insights generation.

Generates per-content-type performance profiles by comparing feature
distributions between all videos and top 10% performers (by viewsPerSubscriber,
compared with videos of the same age when publish dates are available).
Output is raw statistical data — the recommender's LLM handles interpretation.

Firestore output structure:
    insights/{contentType}  — per-type profile (thumbnail + title features + timing)
    insights/contentGaps    — global content gap analysis
    insights/summary        — overview of all content types
    insights/thumbnails     — recommender bridge: thumbnail insights
    insights/titles         — recommender bridge: title insights
    insights/timing         — recommender bridge: timing insights
"""

import argparse
import json
import sys
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import numpy as np

from shared.allowed_values import TITLE_DESC_ALLOWED_VALUES, normalize_value

from .config import config
from .firebase_client import (
    get_all_videos_with_analyses,
    get_saved_profiles_and_gaps,
    initialize_firebase,
    save_insights,
)
from .gaps import GapAnalyzer
from .profiler import (
    MIN_VIDEOS_PER_TYPE,
    compute_feature_correlations,
    compute_feature_profile,
    compute_recency_weight,
    compute_timing_profile,
)
from .recommender_bridge import generate_recommender_documents


def get_views_per_subscriber(video_data: dict) -> float:
    """Get viewsPerSubscriber for a video, computing if not stored."""
    calculated = video_data.get("video", {}).get("calculated", {})
    vps = calculated.get("viewsPerSubscriber")
    if vps is not None and vps >= 0:
        return float(vps)

    views = video_data.get("video", {}).get("viewCount", 0)
    subs = video_data.get("channel", {}).get("subscriberCount", 1)
    if subs and subs > 0:
        return views / subs
    return 0.0


def get_uncapped_views_per_subscriber(video_data: dict) -> float:
    """Get viewsPerSubscriber as it was before remove_outliers() capped it.

    Use this to rank videos. The cap covers all content types together, so in a strong type many videos
    share the same capped value and the best ones can no longer be told apart.
    """
    uncapped = video_data.get("video", {}).get("calculated", {}).get("uncappedViewsPerSubscriber")
    return float(uncapped) if uncapped is not None else get_views_per_subscriber(video_data)


def has_known_engagement(video_data: dict) -> bool:
    """Whether engagementRate is known. The scraper stores None when the channel hides the likes."""
    calculated = video_data.get("video", {}).get("calculated", {})
    return "engagementRate" not in calculated or calculated["engagementRate"] is not None


def get_engagement_rate(video_data: dict) -> float:
    """Get engagementRate for a video."""
    calculated = video_data.get("video", {}).get("calculated", {})
    er = calculated.get("engagementRate")
    if er and er > 0:
        return float(er)
    return 0.0


CONTENT_TYPES = TITLE_DESC_ALLOWED_VALUES["contentSignals.contentType"]


def get_content_type(video_data: dict) -> str:
    """Extract the content type from title analysis as one listed value, "other", or "unknown" when missing.

    The value names the insights/{contentType} document, so "Recipe" and "recipe" must not become two
    groups that write to the same document.
    """
    analysis = video_data.get("title_analysis") or {}
    content_type = (analysis.get("contentSignals") or {}).get("contentType")
    if not isinstance(content_type, str) or not content_type.strip():
        return "unknown"
    return normalize_value(content_type, CONTENT_TYPES, map_unknown=True)


def group_by_content_type(videos: list) -> dict:
    """Group videos by their content type."""
    groups = defaultdict(list)
    for video in videos:
        content_type = get_content_type(video)
        groups[content_type].append(video)
    return dict(groups)


def remove_outliers(
    videos: list,
    get_vps_fn: Callable,
    min_subscribers: int = 1000,
    cap_percentile: int = 95,
) -> tuple[list, dict]:
    """Remove outlier videos based on channel size and winsorize VPS.

    Args:
        videos: List of video data dicts.
        get_vps_fn: Function to get VPS from a video dict.
        min_subscribers: Minimum channel subscribers to include.
        cap_percentile: VPS percentile cap for winsorization.

    Returns:
        Tuple of (filtered_videos, outlier_stats).
    """
    original_count = len(videos)

    filtered = [v for v in videos if (v.get("channel", {}).get("subscriberCount") or 0) >= min_subscribers]
    removed_low_sub = original_count - len(filtered)

    if filtered:
        vps_values = [get_vps_fn(v) for v in filtered]
        cap = float(np.percentile(vps_values, cap_percentile))
        winsorized_count = sum(1 for vps in vps_values if vps > cap)

        for i, (v, vps) in enumerate(zip(filtered, vps_values, strict=True)):
            calculated = v.get("video", {}).get("calculated", {})
            if vps > cap:
                capped_calculated = {**calculated, "viewsPerSubscriber": cap, "uncappedViewsPerSubscriber": vps}
                capped_video = {**v.get("video", {}), "calculated": capped_calculated}
                filtered[i] = {**v, "video": capped_video}
    else:
        cap = 0
        winsorized_count = 0

    stats = {
        "originalCount": original_count,
        "filteredCount": len(filtered),
        "removedLowSubscribers": removed_low_sub,
        "winsorizedCount": winsorized_count,
        "vpsCap": round(cap, 2),
        "minSubscribers": min_subscribers,
    }

    return filtered, stats


MIN_VIDEOS_FOR_AGE_ADJUSTMENT = 10


def _as_datetime(value) -> datetime | None:
    """A Firestore timestamp or ISO string with a time zone, or None when it is missing or unreadable."""
    if isinstance(value, str) and value:
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _age_days(video: dict, now: datetime) -> float | None:
    """How many days a video had to collect the stored views, or None without a publish date.

    The stored views stop at the last scrape or refresh, so the age has to stop there as well.
    """
    published_at = _as_datetime(video.get("publishedAt"))
    if published_at is None:
        return None
    counted_at = _as_datetime(video.get("statsRefreshedAt")) or _as_datetime(video.get("scrapedAt")) or now
    return max((counted_at - published_at).total_seconds() / 86400.0, 1.0)


def age_adjusted_scores(videos: list, metric_fn: Callable) -> list[float] | None:
    """Score each video against videos of the same age instead of by its raw metric.

    Views keep accumulating, so a raw views-per-subscriber split mostly picks old videos. This fits
    log(1 + metric) against log(age in days) across the group and returns each video's residual: how far
    above or below a typical video of its age it is. The age is taken when the views were counted. Views
    counted in the first days still say little about a video, whatever the fit. Returns None when ages are missing or the group is
    too small to fit, so callers can fall back to the raw metric.
    """
    if len(videos) < MIN_VIDEOS_FOR_AGE_ADJUSTMENT:
        return None
    now = datetime.now(UTC)
    ages = [_age_days(v.get("video", {}), now) for v in videos]
    if any(age is None for age in ages):
        return None
    log_age = np.log(np.array(ages, dtype=float))
    if np.ptp(log_age) == 0:
        return None
    log_metric = np.log1p(np.array([max(metric_fn(v), 0.0) for v in videos], dtype=float))
    slope, intercept = np.polyfit(log_age, log_metric, 1)
    return list(log_metric - (intercept + slope * log_age))


def split_top_performers(
    videos: list,
    percentile: int = 90,
    metric_fn: Callable | None = None,
    adjust_for_age: bool = False,
) -> tuple:
    """Split videos into all and top performers by a metric.

    Args:
        videos: List of video data dicts.
        percentile: Percentile threshold for top performers.
        metric_fn: Function to extract metric value (defaults to get_views_per_subscriber).
        adjust_for_age: Rank by the metric relative to videos of the same age (see age_adjusted_scores).
            Falls back to the raw metric when publish dates are missing.

    Returns:
        Tuple of (all_videos, top_videos, threshold_value). The threshold is in the metric's own units:
        with age adjustment it is the lowest metric value among the top videos.
    """
    if metric_fn is None:
        metric_fn = get_views_per_subscriber

    metric_values = [metric_fn(v) for v in videos]

    if not metric_values:
        return videos, [], 0.0

    scores = age_adjusted_scores(videos, metric_fn) if adjust_for_age else None
    if scores is None:
        threshold = float(np.percentile(metric_values, percentile))
        top_videos = [v for v, val in zip(videos, metric_values, strict=True) if val >= threshold]
        return videos, top_videos, threshold

    score_threshold = float(np.percentile(scores, percentile))
    top = [(v, val) for v, val, score in zip(videos, metric_values, scores, strict=True) if score >= score_threshold]
    return videos, [v for v, _ in top], float(min(val for _, val in top))


def _extract_description_analysis(title_analysis: dict) -> dict:
    """Extract the descriptionAnalysis sub-dict for separate profiling.

    Args:
        title_analysis: The full title_description analysis dict.

    Returns:
        The descriptionAnalysis sub-dict, or empty dict if not present.
    """
    return title_analysis.get("descriptionAnalysis", {})


def _compute_recency_weights(videos: list) -> list[float]:
    """Compute recency weights for a list of videos."""
    weights = []
    for v in videos:
        published_at = v.get("video", {}).get("publishedAt", "")
        weights.append(compute_recency_weight(published_at))
    return weights


def _align_weights(videos: list, all_weights: list[float], has_analysis_fn: Callable) -> list[float]:
    """Return weights only for videos that pass the has_analysis_fn filter."""
    return [w for v, w in zip(videos, all_weights, strict=True) if has_analysis_fn(v)]


def generate_content_type_profile(content_type: str, videos: list) -> dict:
    """Generate a complete profile for a content type.

    Includes thumbnail features, title features, description features,
    timing patterns, feature correlations, and engagement profile.
    Each compares all videos vs top 10% performers.
    """
    timestamp = datetime.now(UTC).isoformat()

    all_videos, top_videos, threshold = split_top_performers(
        videos, metric_fn=get_uncapped_views_per_subscriber, adjust_for_age=True
    )
    age_scores = age_adjusted_scores(all_videos, get_uncapped_views_per_subscriber)
    vps_values = [get_views_per_subscriber(v) for v in all_videos]
    avg_vps = float(np.mean(vps_values)) if vps_values else 0

    all_weights = _compute_recency_weights(all_videos)
    weight_by_id = {id(v): w for v, w in zip(all_videos, all_weights, strict=True)}
    top_weights = [weight_by_id[id(v)] for v in top_videos]

    profile = {
        "contentType": content_type,
        "generatedAt": timestamp,
        "summary": {
            "totalVideos": len(all_videos),
            "top10Count": len(top_videos),
            "top10Threshold": round(threshold, 2),
            "top10Selection": "age-adjusted" if age_scores is not None else "raw",
            "avgViewsPerSubscriber": round(avg_vps, 2),
        },
    }

    all_thumb = [v["thumbnail_analysis"] for v in all_videos if v.get("thumbnail_analysis")]
    top_thumb = [v["thumbnail_analysis"] for v in top_videos if v.get("thumbnail_analysis")]
    all_thumb_w = _align_weights(all_videos, all_weights, lambda v: v.get("thumbnail_analysis"))
    top_thumb_w = _align_weights(top_videos, top_weights, lambda v: v.get("thumbnail_analysis"))

    if all_thumb:
        profile["thumbnail"] = {
            "sampleSize": {"all": len(all_thumb), "top10": len(top_thumb)},
            "features": compute_feature_profile(all_thumb, top_thumb, all_thumb_w, top_thumb_w),
        }

    all_title = [v["title_analysis"] for v in all_videos if v.get("title_analysis")]
    top_title = [v["title_analysis"] for v in top_videos if v.get("title_analysis")]
    all_title_w = _align_weights(all_videos, all_weights, lambda v: v.get("title_analysis"))
    top_title_w = _align_weights(top_videos, top_weights, lambda v: v.get("title_analysis"))

    if all_title:
        profile["title"] = {
            "sampleSize": {"all": len(all_title), "top10": len(top_title)},
            "features": compute_feature_profile(all_title, top_title, all_title_w, top_title_w),
        }

    all_desc = [
        desc
        for v in all_videos
        if v.get("title_analysis") and (desc := _extract_description_analysis(v["title_analysis"]))
    ]
    top_desc = [
        desc
        for v in top_videos
        if v.get("title_analysis") and (desc := _extract_description_analysis(v["title_analysis"]))
    ]

    if all_desc:

        def _has_desc(v):
            return v.get("title_analysis") and _extract_description_analysis(v["title_analysis"])

        all_desc_w = _align_weights(all_videos, all_weights, _has_desc)
        top_desc_w = _align_weights(top_videos, top_weights, _has_desc)

        profile["description"] = {
            "sampleSize": {"all": len(all_desc), "top10": len(top_desc)},
            "features": compute_feature_profile(all_desc, top_desc, all_desc_w, top_desc_w),
        }

    profile["timing"] = compute_timing_profile(all_videos, get_views_per_subscriber, age_scores)

    if all_thumb and len(all_thumb) >= 30:
        profile["featureCorrelations"] = {
            "thumbnail": compute_feature_correlations(all_thumb, top_thumb),
        }
        if all_title and len(all_title) >= 30:
            profile["featureCorrelations"]["title"] = compute_feature_correlations(all_title, top_title)

    rated_videos, eng_top_videos, eng_threshold = split_top_performers(
        [v for v in videos if has_known_engagement(v)], metric_fn=get_engagement_rate
    )

    if eng_top_videos:
        rated_thumb = [v["thumbnail_analysis"] for v in rated_videos if v.get("thumbnail_analysis")]
        rated_title = [v["title_analysis"] for v in rated_videos if v.get("title_analysis")]
        eng_top_thumb = [v["thumbnail_analysis"] for v in eng_top_videos if v.get("thumbnail_analysis")]
        eng_top_title = [v["title_analysis"] for v in eng_top_videos if v.get("title_analysis")]

        engagement_profile = {
            "metric": "engagementRate",
            "top10Threshold": round(eng_threshold, 4),
            "top10Count": len(eng_top_videos),
        }

        if eng_top_thumb:
            engagement_profile["thumbnail"] = {
                "sampleSize": {"all": len(rated_thumb), "top10": len(eng_top_thumb)},
                "features": compute_feature_profile(rated_thumb, eng_top_thumb),
            }
        if eng_top_title:
            engagement_profile["title"] = {
                "sampleSize": {"all": len(rated_title), "top10": len(eng_top_title)},
                "features": compute_feature_profile(rated_title, eng_top_title),
            }

        profile["engagementProfile"] = engagement_profile

    return profile


def save_to_file(name: str, data: dict) -> None:
    """Save report to local JSON file."""
    timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    filepath = config.OUTPUTS_DIR / f"{name}_{timestamp}.json"

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    print(f"    Saved to {filepath}")


def save_bridge_documents(profiles: dict, gaps: dict | None, dry_run: bool) -> None:
    """Save complete recommender documents, leaving unavailable profiles unchanged."""
    documents = generate_recommender_documents(profiles, gaps)
    for name, data in documents.items():
        save_to_file(f"bridge_{name}", data)
        if not dry_run:
            save_insights(name, data)
            print(f"    Saved to Firestore: insights/{name}")


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(description="YouTube Intelligence System - Phase 3: Insights")
    parser.add_argument(
        "--type",
        "-t",
        choices=["all", "profiles", "gaps", "bridge"],
        default="all",
        help="Type of insights to generate (profiles=per content type, gaps=content gaps, bridge=recommender bridge only)",
    )
    parser.add_argument("--channel", "-c", help="Single channel ID to process (dry run — only loads this channel)")
    parser.add_argument("--dry-run", action="store_true", help="Skip saving to Firestore (local files only)")

    args = parser.parse_args()

    dry_run = args.dry_run or bool(args.channel)

    print("\n" + "=" * 60)
    print("  YouTube Intelligence System - Phase 3: Insights")
    if dry_run:
        print("  MODE: Dry run" + (f" (channel: {args.channel})" if args.channel else ""))
    print("=" * 60 + "\n")

    print("Initializing Firebase...")
    initialize_firebase()
    print("Connected\n")

    if args.type == "bridge" and not args.channel:
        profiles, gap_report = get_saved_profiles_and_gaps()
        if not profiles:
            print("No saved content profiles found. Run --type profiles or --type all first.")
            sys.exit(1)
        save_bridge_documents(profiles, gap_report, dry_run)
        print(f"\nRecommender bridge rebuilt from {len(profiles)} saved profiles.")
        return

    if args.channel:
        print(f"Loading videos for channel {args.channel}...")
    else:
        print("Loading all videos with analyses...")
    videos = get_all_videos_with_analyses(channel_id=args.channel)
    print(f"  Loaded {len(videos)} videos with analyses")

    if not videos:
        print("\nNo analyzed videos found. Run Phase 2 first.")
        sys.exit(1)

    print("\nRemoving outliers...")
    videos, outlier_stats = remove_outliers(videos, get_views_per_subscriber)
    print(
        f"  Removed {outlier_stats['removedLowSubscribers']} videos from low-subscriber channels (<{outlier_stats['minSubscribers']} subs)"
    )
    print(f"  Winsorized {outlier_stats['winsorizedCount']} videos at VPS cap {outlier_stats['vpsCap']}")
    print(f"  Remaining: {outlier_stats['filteredCount']} videos")

    if not videos:
        print("No videos remain after filtering. Existing insights were preserved.")
        sys.exit(1)

    groups = group_by_content_type(videos)
    print(f"\n  Found {len(groups)} content types:")
    for ct, vids in sorted(groups.items(), key=lambda x: -len(x[1])):
        print(f"    {ct}: {len(vids)} videos")

    print("\n" + "-" * 60)

    generated_profiles = {}

    if args.type in ["all", "profiles", "bridge"]:
        print("\nGenerating content type profiles...")

        for content_type, type_videos in sorted(groups.items(), key=lambda x: -len(x[1])):
            if len(type_videos) < MIN_VIDEOS_PER_TYPE:
                print(f"  Skipping '{content_type}' ({len(type_videos)} videos, need {MIN_VIDEOS_PER_TYPE})")
                continue

            print(f"\n  Profiling '{content_type}' ({len(type_videos)} videos)...")
            profile = generate_content_type_profile(content_type, type_videos)

            doc_name = content_type
            if args.type != "bridge":
                save_to_file(doc_name, profile)
                if not dry_run:
                    save_insights(doc_name, profile)
                    print(f"    Saved to Firestore: insights/{doc_name}")

            generated_profiles[doc_name] = profile

    gap_report = None
    if args.type in ["all", "gaps", "bridge"]:
        print("\nGenerating content gap analysis...")
        gap_analyzer = GapAnalyzer(videos, get_views_per_subscriber)

        gap_report = {
            "generatedAt": datetime.now(UTC).isoformat(),
            "totalVideos": len(videos),
            "contentGaps": gap_analyzer.find_content_gaps(),
            "keywordGaps": gap_analyzer.analyze_keyword_gaps(),
            "formatGaps": gap_analyzer.analyze_format_gaps(),
        }

        save_to_file("contentGaps", gap_report)

    if args.type in ["all", "bridge", "gaps"]:
        print("\nGenerating recommender bridge documents...")
        save_bridge_documents(generated_profiles, gap_report, dry_run)

    summary = {
        "generatedAt": datetime.now(UTC).isoformat(),
        "totalVideos": len(videos),
        "outlierStats": outlier_stats,
        "contentTypes": [
            {
                "type": ct,
                "count": len(vids),
                "avgViewsPerSubscriber": round(float(np.mean([get_views_per_subscriber(v) for v in vids])), 2),
            }
            for ct, vids in sorted(groups.items(), key=lambda x: -len(x[1]))
        ],
    }
    if args.type in ["all", "profiles"]:
        summary["profiles"] = sorted(generated_profiles)
    if not dry_run:
        # Merged, so a gaps run keeps the list of profiles.
        save_insights("summary", summary, merge=True)
        print("\n    Saved summary to Firestore: insights/summary")
    save_to_file("summary", summary)

    print("\n" + "=" * 60)
    print("  Insights Generation Complete!")
    print("=" * 60)
    print(f"\n  Profiles generated: {len(generated_profiles)}")
    print(f"  Content types found: {len(groups)}")
    print(f"  Total videos: {len(videos)}")
    print("  Metric: viewsPerSubscriber")
    print(f"\n  Output files: {config.OUTPUTS_DIR}")
    print("  Firestore: insights/{contentType}, insights/contentGaps, insights/summary")
    print("  Recommender bridge: insights/thumbnails, insights/titles, insights/timing")
    print("\n" + "=" * 60 + "\n")


if __name__ == "__main__":
    main()
