"""Run local checks for all phases: python scripts/verify.py.

Install requirements.txt, Ruff, and both npm projects before running.
Use --contracts-only to check the Python insights output with the real TypeScript consumer.
No check calls a production service.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


LINT_PATHS = ["analyzer", "insights", "shared", "tests", "eval", "conftest.py", "scripts/verify.py"]


def check_toolchain():
    """Fail early on the interpreter or Ruff version that CI would reject."""
    if sys.version_info[:2] != (3, 11):
        sys.exit(f"Use Python 3.11 (the .venv); this is {sys.version.split()[0]}. The pinned scipy needs 3.11.")
    pinned = re.search(r"ruff==([0-9.]+)", (ROOT / ".github/workflows/ci.yml").read_text()).group(1)
    try:
        installed = subprocess.run(
            [sys.executable, "-m", "ruff", "--version"], capture_output=True, text=True, check=True
        ).stdout.split()[-1]
    except (subprocess.CalledProcessError, FileNotFoundError):
        sys.exit(f"Install Ruff first: python -m pip install ruff=={pinned}")
    if installed != pinned:
        sys.exit(f"CI pins ruff=={pinned} but {installed} is installed: python -m pip install ruff=={pinned}")


def node_environment():
    environment = os.environ.copy()
    environment["NODE_OPTIONS"] = f"{environment.get('NODE_OPTIONS', '')} --throw-deprecation".strip()
    return environment


def check_insights_contract():
    from insights.src.gaps import GapAnalyzer
    from insights.src.main import generate_content_type_profile, get_views_per_subscriber
    from insights.src.recommender_bridge import generate_recommender_documents

    # 100 recipes about one subject, too common to be an opportunity, and 10 about a rare one that does well.
    videos = [
        {
            "video": {
                "calculated": {
                    "viewsPerSubscriber": (i + 1) / 50 if i < 100 else 4,
                    "publishDayOfWeek": "Monday" if i % 4 else "Friday",
                    "publishHourIST": 12,
                },
            },
            "title_analysis": {
                "contentSignals": {"contentType": "recipe", "isRecipe": True},
                "structure": {"pattern": f"free text {i}", "patternType": "question" if i >= 90 else "statement"},
                "hooks": {"powerWords": "secret, easy" if i >= 90 else "simple"},
                "keywords": {
                    "niche": "cooking",
                    "subNiche": "biryani" if i < 100 else "millet dosa",
                    "primaryKeyword": "rare" if i >= 105 else "recipe",
                },
            },
        }
        for i in range(110)
    ]
    profile = generate_content_type_profile("recipe", videos)
    analyzer = GapAnalyzer(videos, get_views_per_subscriber)
    gaps = {
        "totalVideos": len(videos),
        "contentGaps": analyzer.find_content_gaps(),
        "keywordGaps": analyzer.analyze_keyword_gaps(),
        "formatGaps": analyzer.analyze_format_gaps(),
    }
    full = generate_recommender_documents({"recipe": profile}, gaps)
    for video in videos:
        video["video"]["calculated"].pop("publishDayOfWeek")
        video["video"]["calculated"].pop("publishHourIST")
    sparse = generate_recommender_documents({"recipe": generate_content_type_profile("recipe", videos)}, gaps)
    # The day and the hour are known, but no slot has enough videos.
    separate = {**full, "timing": {**full["timing"], "bestTimes": {**full["timing"]["bestTimes"], "optimal": {}}}}
    consumer_check = """
        const assert = require('node:assert/strict');
        const fs = require('node:fs');
        const core = require('./src/recommendation-core.ts');
        const { formatRecommendation, formatIdeas } = require('./src/formatter.ts');
        const { full, sparse, separate } = JSON.parse(fs.readFileSync(0, 'utf8'));
        const context = core.buildContext(full);
        assert(context.includes('secret'));
        assert.match(context, /question \\(\\d+\\.\\dx as common in top videos\\)/);
        assert.match(context, /cooking\\/millet dosa \\(opportunity score: 100 of 100\\)/);
        assert.match(core.getPostingRecommendation(full).reasoning, /^\\d+ videos published on (Monday|Friday) at 12:00 IST/);
        assert.match(core.getPostingRecommendation(separate).reasoning, /measured separately/);
        const ideasContext = core.buildIdeasContext(full);
        assert(ideasContext.includes('rare'));
        assert(ideasContext.includes('4.5% usage'));
        assert(ideasContext.includes('recipe'));
        assert.match(ideasContext, /cooking\\/millet dosa \\(opportunity: 100 of 100, 4\\.0 views per subscriber, videos: 10\\)/);
        assert.match(core.generatePrediction('Hyderabadi Biryani', 'recipe', full, 'v1').riskFactors.join(), /saturated/);
        for (const insights of [full, sparse, separate]) {
            const result = core.generateFromTemplates('Biryani', 'recipe', undefined, 'Telugu audience', insights, null);
            assert.doesNotThrow(() => formatRecommendation(result));
            assert(result.tags.characterCount <= 500);
            const ideas = core.generateIdeasFromTemplates('recipe', insights);
            assert.equal(ideas[0].topic, 'millet dosa');
            for (const idea of ideas) assert(idea.opportunityScore >= 1 && idea.opportunityScore <= 100, JSON.stringify(idea));
            assert.doesNotThrow(() => formatIdeas({ ideas, metadata: result.metadata }));
            for (const text of [JSON.stringify([result, ideas]), core.buildContext(insights), core.buildIdeasContext(insights)]) {
                assert.doesNotMatch(text, /undefined|NaN|opportunity(?: score)?: 0/);
            }
        }
        console.log('Python insights and TypeScript recommendations agree.');
    """
    subprocess.run(
        ["node", "--require", "tsx/cjs", "--eval", consumer_check],
        input=json.dumps({"full": full, "sparse": sparse, "separate": separate}),
        text=True,
        cwd=ROOT / "functions",
        env=node_environment(),
        check=True,
    )


def main():
    warnings.filterwarnings("error", category=DeprecationWarning)
    warnings.filterwarnings("error", category=FutureWarning)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contracts-only", action="store_true")
    args = parser.parse_args()
    if not args.contracts_only:
        check_toolchain()
        checks = [
            (ROOT, [sys.executable, "-m", "pytest", "-q"]),
            (ROOT, [sys.executable, "-m", "ruff", "check", *LINT_PATHS]),
            (
                ROOT,
                [sys.executable, "-m", "ruff", "format", "--check", *LINT_PATHS],
            ),
            (ROOT / "scraper", ["npm", "exec", "--", "tsc", "--noEmit"]),
            (ROOT / "scraper", ["npm", "test"]),
            (ROOT / "functions", ["npm", "exec", "--", "tsc", "--noEmit"]),
            (ROOT / "functions", ["npm", "test", "--", "--runInBand"]),
        ]
        for directory, command in checks:
            print(f"\nRunning {' '.join(command)} in {directory.relative_to(ROOT) or '.'}", flush=True)
            subprocess.run(command, cwd=directory, env=node_environment() if command[0] == "npm" else None, check=True)
    check_insights_contract()


if __name__ == "__main__":
    main()
