"""The numbers that reach the prompts must come from enough videos and mean what the text says."""

from datetime import UTC, datetime, timedelta

import pytest

from insights.src.gaps import MIN_VIDEOS_FOR_FORMAT, GapAnalyzer
from insights.src.main import (
    generate_content_type_profile,
    get_views_per_subscriber,
    remove_outliers,
    split_top_performers,
)
from insights.src.profiler import compute_timing_profile
from insights.src.recommender_bridge import MIN_VIDEOS_PER_SLOT, generate_recommender_documents

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _video(vps, *, day="Monday", hour=12, title=None, thumbnail=None, **fields):
    return {
        "channel": {"subscriberCount": 10_000},
        "video": {
            "calculated": {"viewsPerSubscriber": vps, "publishDayOfWeek": day, "publishHourIST": hour},
            **fields,
        },
        "title_analysis": {"contentSignals": {"contentType": "recipe"}, **(title or {})},
        "thumbnail_analysis": thumbnail,
    }


def _titles(videos, name="recipe"):
    return generate_recommender_documents({name: generate_content_type_profile(name, videos)}, None)["titles"]


# Title patterns


def test_winning_patterns_come_from_the_listed_pattern_types():
    """structure.pattern is free text with more than 20 values, which the profiler leaves out."""
    videos = [
        _video(
            i + 1,
            title={
                "structure": {
                    "pattern": f"free text {i}",
                    "patternType": "question" if i % 4 == 0 or i >= 180 else "list",
                }
            },
        )
        for i in range(200)
    ]
    patterns = _titles(videos)["winningPatterns"]
    assert [pattern["pattern"] for pattern in patterns] == ["question"]
    assert patterns[0]["lift"] > 1.5
    assert patterns[0]["sampleSize"] == 65


def test_old_analyses_without_a_pattern_type_still_give_patterns():
    videos = [_video(i + 1, title={"structure": {"pattern": "howto" if i >= 170 else "plain"}}) for i in range(200)]
    assert [pattern["pattern"] for pattern in _titles(videos)["winningPatterns"]] == ["howto"]


def test_patterns_of_a_type_that_never_uses_them_count_in_both_rates():
    """The top rate and the overall rate must be taken over the same videos."""
    asks = [_video(i + 1, title={"structure": {"patternType": "question" if i >= 100 else "list"}}) for i in range(200)]
    never = [_video(i + 1, title={"structure": {"patternType": "list"}}) for i in range(200)]
    profiles = {
        "recipe": generate_content_type_profile("recipe", asks),
        "vlog": generate_content_type_profile("vlog", never),
    }
    question = generate_recommender_documents(profiles, None)["titles"]["winningPatterns"][0]
    assert question["pattern"] == "question"
    assert question["lift"] == pytest.approx(2.0)


# Power words


def test_one_video_does_not_make_a_power_word():
    videos = [_video(i + 1, title={"hooks": {"powerWords": "secret" if i == 29 else "tasty"}}) for i in range(30)]
    assert "powerWords" not in _titles(videos)


def test_a_word_that_top_videos_use_no_more_often_is_no_power_word():
    # 11 of 100 top videos against 100 of 1000 overall is chance.
    videos = [
        _video(i + 1, title={"hooks": {"powerWords": "easy" if i % 10 == 0 or i == 999 else "tasty"}})
        for i in range(1000)
    ]
    assert "powerWords" not in _titles(videos)


def test_a_word_repeated_in_one_title_counts_once():
    videos = [_video(i + 1, title={"structure": {"words": ["easy", "easy"]}}) for i in range(40)]
    features = generate_content_type_profile("recipe", videos)["title"]["features"]
    assert features["structure"]["words"]["topItems"]["easy"]["all"] == 1.0


def test_words_in_a_thumbnail_list_are_not_reported_as_thumbnail_elements():
    videos = [
        _video(i + 1, thumbnail={"colors": {"dominant": ["red"] if i >= 180 else ["blue"], "isBright": i >= 180}})
        for i in range(200)
    ]
    documents = generate_recommender_documents({"recipe": generate_content_type_profile("recipe", videos)}, None)
    elements = documents["thumbnails"]["topPerformingElements"]
    assert [item["element"] for item in elements["colors"]] == ["colors.isBright"]


# Content gaps


def _gap_video(niche, vps, *, primary="", secondary="", signals=None):
    return {
        "title_analysis": {
            "keywords": {"niche": niche, "primaryKeyword": primary, "secondaryKeywords": secondary},
            "contentSignals": signals or {},
        },
        "video": {"calculated": {"viewsPerSubscriber": vps}},
    }


def test_a_topic_is_never_both_an_opportunity_and_saturated():
    videos = [_gap_video("biryani", 0.2) for _ in range(60)]
    for topic in range(8):
        videos += [_gap_video(f"topic {topic}", 0.9) for _ in range(5)]
    gaps = GapAnalyzer(videos, get_views_per_subscriber).find_content_gaps()
    assert [topic["topic"] for topic in gaps["saturatedTopics"]] == ["biryani"]
    assert len(gaps["highOpportunity"]) == 8
    assert "biryani" not in {topic["topic"] for topic in gaps["highOpportunity"]}


def test_a_rare_topic_with_poor_results_is_no_opportunity():
    videos = [_gap_video("good", 2.0) for _ in range(50)] + [_gap_video("rare and weak", 1.0) for _ in range(3)]
    gaps = GapAnalyzer(videos, get_views_per_subscriber).find_content_gaps()
    assert [topic["topic"] for topic in gaps["highOpportunity"]] == ["good"]


def test_opportunity_scores_reach_the_api_as_1_to_100():
    """The prompt asks Gemini for scores from 1 to 100 and compares them with these."""
    videos = [_gap_video("best", 8.0) for _ in range(3)]
    videos += [_gap_video("good", 6.0) for _ in range(11)]
    videos += [_gap_video("common", 0.5) for _ in range(300)]
    report = {"contentGaps": GapAnalyzer(videos, get_views_per_subscriber).find_content_gaps()}
    first = generate_recommender_documents({}, report)["contentGaps"]
    assert [(gap["topic"], gap["opportunityScore"]) for gap in first["highOpportunity"]] == [
        ("best", 100),
        ("good", 25),
    ]
    # A bridge-only run reads this document back and must not change the scores.
    again = generate_recommender_documents({}, first)["contentGaps"]
    assert again["highOpportunity"] == first["highOpportunity"]


def test_keyword_repeated_in_one_video_counts_once():
    videos = [_gap_video("food", 50.0, primary="Viral Dish ", secondary="viral dish, x")]
    videos += [_gap_video("food", 1.0, primary="rice") for _ in range(40)]
    gaps = GapAnalyzer(videos, get_views_per_subscriber).analyze_keyword_gaps()
    assert gaps["highValueKeywords"] == []
    assert gaps["totalKeywords"] == 3


def test_a_format_needs_enough_videos_to_be_recommended():
    few = [_gap_video("food", 50.0, signals={"isChallenge": True}) for _ in range(MIN_VIDEOS_FOR_FORMAT - 1)]
    many = [_gap_video("food", 2.0, signals={"isRecipe": True}) for _ in range(40)]
    gaps = GapAnalyzer(few + many, get_views_per_subscriber).analyze_format_gaps()
    assert [item["format"] for item in gaps["formatPerformance"]] == ["recipe"]
    assert gaps["recommendedFormats"] == []


# Posting time


def _timing(videos):
    profile = generate_content_type_profile("recipe", videos)
    return generate_recommender_documents({"recipe": profile}, None)["timing"]["bestTimes"]


def test_no_slot_is_recommended_that_nobody_measured():
    videos = [_video(4.0, day="Sunday", hour=18) for _ in range(MIN_VIDEOS_PER_SLOT - 1)]
    videos += [_video(5.0, day="Tuesday", hour=6) for _ in range(MIN_VIDEOS_PER_SLOT - 1)]
    videos += [_video(1.0, day="Tuesday", hour=20) for _ in range(MIN_VIDEOS_PER_SLOT - 1)]
    times = _timing(videos)
    assert times["optimal"] == {}
    assert times["byDayOfWeek"][0]["day"] == "Sunday"
    assert times["byHourIST"][0]["hour"] == 6


def test_the_best_slot_is_a_measured_one_with_its_own_numbers():
    videos = [_video(4.0, day="Sunday", hour=18) for _ in range(MIN_VIDEOS_PER_SLOT)]
    videos += [_video(1.0, day="Tuesday", hour=6) for _ in range(3 * MIN_VIDEOS_PER_SLOT)]
    optimal = _timing(videos)["optimal"]
    assert (optimal["day"], optimal["hourIST"]) == ("Sunday", 18)
    assert optimal["videoCount"] == MIN_VIDEOS_PER_SLOT
    assert optimal["multiplier"] == pytest.approx(4.0 / 1.75, abs=0.01)


def test_posting_times_compare_videos_of_the_same_age():
    """A channel that used to post on Mondays has old Monday videos with more views. The day did not cause that."""
    now = datetime.now(UTC)
    videos = []
    for i in range(400):
        age = 30 + i * 5
        # Views grow with age. At the same age a Friday video gets half as many again.
        day = "Monday" if i % 10 < (2 if i < 200 else 8) else "Friday"
        videos.append(
            _video(
                (age / 100) * (1.5 if day == "Friday" else 1.0),
                day=day,
                publishedAt=(now - timedelta(days=age)).isoformat(),
                scrapedAt=now.isoformat(),
            )
        )
    raw = {entry["day"]: entry for entry in compute_timing_profile(videos, get_views_per_subscriber)["bestDays"]}
    assert raw["Monday"]["avgViewsPerSubscriber"] > raw["Friday"]["avgViewsPerSubscriber"]
    assert [entry["day"] for entry in _timing(videos)["byDayOfWeek"]] == ["Friday", "Monday"]


def test_a_strong_content_type_does_not_decide_the_best_day():
    """Challenges get ten times the views of recipes; posting them on Fridays does not make Friday better."""
    recipes = [_video(1.0, day=DAYS[i % 4]) for i in range(100)]
    challenges = [_video(10.0, day="Friday" if i % 2 else "Monday") for i in range(100)]
    profiles = {
        "recipe": generate_content_type_profile("recipe", recipes),
        "challenge": generate_content_type_profile("challenge", challenges),
    }
    days = generate_recommender_documents(profiles, None)["timing"]["bestTimes"]["byDayOfWeek"]
    assert {entry["multiplier"] for entry in days} == {1.0}


# Age and outliers


def test_age_is_measured_when_the_views_were_counted():
    """The views stop at the last scrape, so the age has to stop there too."""
    now = datetime.now(UTC)
    videos, hits = [], []
    for i in range(100):
        published = now - timedelta(days=20 * i + 40)
        counted = published + timedelta(days=30) if i < 50 else now
        age = (counted - published).days
        hit = i % 10 == 0
        video = _video(
            (age**0.5) * (3 if hit else 1),
            publishedAt=published.isoformat(),
            scrapedAt=counted.isoformat(),
        )
        videos.append(video)
        if hit:
            hits.append(video)
    _, top, _ = split_top_performers(videos, adjust_for_age=True)
    assert all(any(hit is video for video in top) for hit in hits)


def test_a_refresh_moves_the_age_forward():
    from insights.src.main import _age_days

    published = datetime(2026, 1, 1, tzinfo=UTC)
    video = {
        "publishedAt": published.isoformat(),
        "scrapedAt": (published + timedelta(days=5)).isoformat(),
        "statsRefreshedAt": published + timedelta(days=90),
    }
    now = published + timedelta(days=300)
    assert _age_days(video, now) == pytest.approx(90)
    video.pop("statsRefreshedAt")
    assert _age_days(video, now) == pytest.approx(5)
    video.pop("scrapedAt")
    assert _age_days(video, now) == pytest.approx(300)


def test_the_cap_does_not_hide_the_best_videos_of_a_strong_type():
    weak = [_video(1.0 + i / 1000) for i in range(950)]
    strong = [_video(float(i + 2), title={"hooks": {"hasSecret": i >= 72}}) for i in range(80)]
    videos, stats = remove_outliers(weak + strong, get_views_per_subscriber)
    assert stats["vpsCap"] < 60
    profile = generate_content_type_profile("challenge", videos[950:])
    assert profile["summary"]["top10Count"] == 8
    assert profile["title"]["features"]["hooks"]["hasSecret"]["top10"] == 1.0
    assert profile["summary"]["avgViewsPerSubscriber"] < sum(range(2, 82)) / 80


def test_videos_with_hidden_likes_stay_out_of_the_engagement_comparison():
    def video(engagement, element):
        return {
            "video": {"calculated": {"viewsPerSubscriber": 1.0, "engagementRate": engagement}},
            "thumbnail_analysis": {"composition": {"layoutType": element}},
        }

    videos = [video(5.0, "split-frame")] * 4 + [video(1.0, "single-subject")] * 36 + [video(None, "collage")] * 20
    profile = generate_content_type_profile("recipe", videos)["engagementProfile"]

    assert profile["top10Count"] == 4
    assert profile["top10Threshold"] > 1.0
    assert profile["thumbnail"]["sampleSize"] == {"all": 40, "top10": 4}
    assert "collage" not in str(profile["thumbnail"]["features"])


def test_no_engagement_comparison_when_all_likes_are_hidden():
    video = {
        "video": {"calculated": {"viewsPerSubscriber": 1.0, "engagementRate": None}},
        "thumbnail_analysis": {"composition": {"layoutType": "collage"}},
    }
    assert "engagementProfile" not in generate_content_type_profile("recipe", [video] * 40)
