"""Cross-phase rules that used to live only in prose. Each test names the rule it enforces."""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SOURCE_DIRS = ["analyzer/src", "insights/src", "shared", "scraper/src", "scraper/scripts", "functions/src"]
SUBCOLLECTIONS = {"videos", "analysis"}


def _sources(*suffixes):
    for directory in SOURCE_DIRS:
        for path in (ROOT / directory).rglob("*"):
            if path.suffix in suffixes and "node_modules" not in path.parts:
                yield path


def _tracked_markdown():
    skip = {"node_modules", ".venv", ".git"}
    return [p for p in ROOT.rglob("*.md") if not skip & set(p.relative_to(ROOT).parts)]


def test_python_and_typescript_use_the_same_gemini_model():
    python = re.search(r'GEMINI_MODEL = "([^"]+)"', (ROOT / "shared/constants.py").read_text()).group(1)
    typescript = re.search(
        r"GEMINI_MODEL = '([^']+)'", (ROOT / "functions/src/gemini-client.ts").read_text(encoding="utf-8")
    ).group(1)
    assert python == typescript


def _collections_used_in_code():
    names = set()
    literal = re.compile(r"""\bcollection\(\s*["']([A-Za-z_]+)["']""")
    constant = re.compile(r"""\b[A-Z_]*COLLECTION[A-Z_]*\s*[:=]\s*["']([A-Za-z_]+)["']""")
    for path in _sources(".py", ".ts"):
        text = path.read_text(encoding="utf-8")
        names.update(literal.findall(text))
        names.update(constant.findall(text))
    return names - SUBCOLLECTIONS


def test_every_firestore_collection_has_an_explicit_security_rule():
    """firestore.rules is the list of collections; a new collection needs a deliberate rule."""
    rules = (ROOT / "firestore.rules").read_text()
    ruled = set(re.findall(r"match /([A-Za-z_]+)/\{", rules))
    missing = _collections_used_in_code() - ruled
    assert not missing, f"Add a match block to firestore.rules for: {sorted(missing)}"


def test_dependabot_stays_removed():
    """Dependencies are updated by hand on purpose."""
    assert not (ROOT / ".github/dependabot.yml").exists()
    assert not (ROOT / ".github/dependabot.yaml").exists()


def test_workflow_actions_are_pinned_to_a_commit():
    """A tag such as v1 can be moved to other code, which would then run with the repository's secrets."""
    pinned = re.compile(r"uses: [\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+$")
    loose = [
        f"{path.name}: {line.strip()}"
        for path in sorted((ROOT / ".github/workflows").glob("*.yml"))
        for line in path.read_text().splitlines()
        if "uses:" in line and not pinned.search(line)
    ]
    assert not loose, f"Use the full commit and write the version behind it: {loose}"


def _defined_cli_flags():
    flags = set()
    for path in ("analyzer/src/main.py", "insights/src/main.py"):
        flags.update(re.findall(r'add_argument\(\s*"(--[a-z-]+)"', (ROOT / path).read_text()))
    for path in ("scraper/src/index.ts", "functions/src/cli.ts"):
        flags.update(re.findall(r"'(--[a-z-]+)'", (ROOT / path).read_text(encoding="utf-8")))
    return flags


DOC_COMMAND = re.compile(r"(?:python -m src\.main|npm start --|npm run recommend --)([^\n`|#]*)")


@pytest.mark.parametrize("doc", _tracked_markdown(), ids=lambda p: str(p.relative_to(ROOT)))
def test_documented_commands_exist(doc):
    """Docs may show commands, but only ones the code accepts."""
    text = doc.read_text(encoding="utf-8")
    defined = _defined_cli_flags()
    unknown = {flag for args in DOC_COMMAND.findall(text) for flag in re.findall(r"--[a-z-]+", args)} - defined
    assert not unknown, f"{doc.name} documents flags no CLI defines: {sorted(unknown)}"

    npm_scripts = set()
    for package in ("scraper/package.json", "functions/package.json"):
        npm_scripts.update(json.loads((ROOT / package).read_text())["scripts"])
    unknown_scripts = set(re.findall(r"npm run ([a-z:-]+)", text)) - npm_scripts
    assert not unknown_scripts, f"{doc.name} documents npm scripts that do not exist: {sorted(unknown_scripts)}"

    for script in re.findall(r"\bscripts/([A-Za-z_-]+\.(?:ts|py))", text):
        assert (ROOT / "scraper/scripts" / script).exists() or (ROOT / "scripts" / script).exists(), script


@pytest.mark.parametrize("doc", _tracked_markdown(), ids=lambda p: str(p.relative_to(ROOT)))
def test_relative_doc_links_resolve(doc):
    text = doc.read_text(encoding="utf-8")
    for target in re.findall(r"\]\((?!https?:|mailto:|#)([^)#\s]+)", text):
        assert (doc.parent / target).exists(), f"{doc.relative_to(ROOT)} links to missing {target}"


def test_root_instructions_are_the_condition_the_ablation_kept():
    """CLAUDE.md is condition C of eval/ablation, which the pre-registered prune rule kept; change both together."""
    variant = ROOT / "eval/ablation/variants/C.md"
    if not variant.exists():
        pytest.skip("eval/ is not copied into ablation clones")
    assert (ROOT / "CLAUDE.md").read_text() == variant.read_text()
