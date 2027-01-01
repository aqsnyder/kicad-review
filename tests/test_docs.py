"""What the documents say is what the tool does: every command, notes file, file name and version in them."""
import ast
import re
import shlex
import tomllib
from importlib import resources
from pathlib import Path

import pytest

from kicad_review import __version__, checks, cli, notes

ROOT = Path(__file__).parents[1]
GUIDE = resources.files("kicad_review").joinpath("guide.md").read_text(encoding="utf-8")
DOCS = {name: (ROOT / name).read_text(encoding="utf-8")
        for name in ("README.md", "SKILL.md", "CONTRIBUTING.md", "CHANGELOG.md")}
DOCS["guide.md"] = GUIDE


def commands():
    """Every line of a code block, and every `kicad-review ...` in the text, that calls the tool."""
    for name, text in DOCS.items():
        if name == "CHANGELOG.md":
            continue
        blocks = re.findall(r"```\w*\n(.*?)```", text, re.S)
        lines = [line.strip().removeprefix("$ ").removeprefix("- run: ").removeprefix("run: ") for b in blocks
                 for line in b.splitlines()]
        lines += re.findall(r"`(kicad-review [^`]+)`", re.sub(r"```.*?```", "", text, flags=re.S))
        for line in lines:
            if line.startswith("kicad-review "):
                yield pytest.param(line, id=f"{name}: {line}")


@pytest.mark.parametrize("line", list(commands()))
def test_every_command_in_the_documents_is_understood(line):
    args = cli._parser().parse_args(shlex.split(line, comments=True)[1:])
    assert callable(args.run)


@pytest.mark.parametrize("name", ["README.md", "guide.md"])
def test_every_notes_file_in_the_documents_can_be_read(name, tmp_path):
    blocks = re.findall(r"```toml\n(.*?)```", DOCS[name], re.S)
    assert blocks
    for text in blocks:
        file = tmp_path / "x.review.toml"
        file.write_text(text, encoding="utf-8")
        read = notes.load(file)
        assert read.notes and read.decisions and not read.messages


def test_every_key_of_the_notes_file_is_in_the_guide():
    table = tomllib.loads(re.search(r"```toml\n(.*?)```", GUIDE, re.S)[1])
    shown = {"board": table["board"], "check": table["check"], "note": table["note"][0], "decision": table["decision"][0],
             "versions": re.findall(r"a table `\[versions\]`, `(\w+) = \[\.\.\.\]`", GUIDE)}
    for name, keys in notes.KEYS.items():
        for key in keys:
            if (name, key) not in (("note", "sheet"), ("board", "sha256")):     # told in a comment, and for the page alone
                assert key in shown[name], f"{name}: {key}"


def test_every_option_is_in_the_help_and_the_important_ones_are_told():
    text = "\n".join(DOCS.values())
    for option in ("--need", "--drc", "--erc", "--since", "--variant", "--no-record", "--kicad-cli", "--json", "--part",
                   "--net", "--open"):
        assert option in text, option


def test_the_messages_in_the_guide_are_the_tools_own_words():
    said = []
    for path in (ROOT / "src" / "kicad_review").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                said.append(node.value)
            elif isinstance(node, ast.JoinedStr):
                said.append("".join(v.value if isinstance(v, ast.Constant) else "…" for v in node.values))
    table = GUIDE.split("## When something is refused")[1]
    messages = re.findall(r"^\| `(.+?)` \|", table, re.M)
    assert len(messages) > 5
    for m in messages:
        assert any(m.replace("DRC", "…") in s or m in s for s in said), m


def test_the_guide_lists_every_check_of_this_tool():
    table = GUIDE.split("## What this tool checks itself")[1].split("\n## ")[0]
    rows = re.findall(r"^\| (.+?) \| (high|medium|low) \|", table, re.M)
    assert sorted(name for name, _ in rows) == sorted(checks.GROUPS.values())
    assert [s for _, s in rows] == sorted((s for _, s in rows), key=["high", "medium", "low"].index)


def test_the_files_named_for_contributors_exist():
    package = ROOT / "src" / "kicad_review"
    table = DOCS["CONTRIBUTING.md"].split("## Where things are")[1].split("## ")[0]
    first = "\n".join(line.split("|")[1] for line in table.splitlines() if line.startswith("| `"))
    named = re.findall(r"`([\w/.]+)`", first)
    assert len(named) > 15
    for name in named:
        assert (package / name).exists(), name
    told = {Path(n).name for n in named}
    missing = {p.name for p in package.glob("*.py")} - told - {"__init__.py", "__main__.py", "errors.py", "text.py"}
    assert not missing


def test_the_links_to_files_of_the_repository_lead_somewhere():
    for name in ("README.md", "CONTRIBUTING.md"):
        for link in re.findall(r"\]\((?!https?:)([^)#]+)\)", DOCS[name]):
            assert (ROOT / link).exists(), f"{name}: {link}"


def test_the_versions_agree():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["version"] == __version__ == re.search(r"^## \[(.+?)\]", DOCS["CHANGELOG.md"], re.M)[1]


def test_no_file_holds_a_line_that_is_too_long():
    for path in [*(ROOT / "src").rglob("*.py"), *(ROOT / "tests").glob("*.py"),
                 *(ROOT / n for n in DOCS if n != "guide.md")]:
        if "copied" not in path.parts and path.name != "sample.py":
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                assert len(line) <= 160 or line.startswith(("|", "description:", "  - ", "- ")), f"{path.name}:{n}"
