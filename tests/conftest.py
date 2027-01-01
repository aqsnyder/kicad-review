"""What the tests share: where KiCad is, its demo projects, and a place to work in.

The tests in test_*_kicad.py compare the tool with KiCad itself. They use the kicad-cli of KICAD_CLI, else the one on the
PATH, and KiCad's demo projects beside it (or in the folder KICAD_REVIEW_DEMOS). Without a kicad-cli they are skipped, and
so are those that ask kicad-physics or kicad-spice if these are not installed. With KICAD_REVIEW_REQUIRE_KICAD=1 nothing is
skipped: the tests stop if one of them is missing. So it is on GitHub, which runs them in KiCad's own images. On Windows it
is set to "kicad" there, which leaves out the study tools."""
import base64
import gzip
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

CLI = shutil.which(os.environ.get("KICAD_CLI", "kicad-cli"))
REQUIRED = os.environ.get("KICAD_REVIEW_REQUIRE_KICAD")
SMALL = 12e6                                          # bytes: two demo boards are far larger, and slow for KiCad too


def _version():
    if not CLI:
        return 0, 0, 0
    out = subprocess.run([CLI, "version"], capture_output=True, text=True).stdout
    return tuple(int(n) for n in re.findall(r"\d+", out)[:3]) or (0, 0, 0)


VERSION = _version()
MAJOR = VERSION[0]
DEMOS = Path(os.environ.get("KICAD_REVIEW_DEMOS") or (
    Path(CLI).resolve().parents[1] / "share" / "kicad" / "demos" if CLI else "no-kicad"))


def demo_boards():
    """The small demo boards, as paths below the demo folder without their ending."""
    found = sorted(p for p in DEMOS.rglob("*.kicad_pcb") if p.stat().st_size < SMALL) if DEMOS.is_dir() else []
    return [p.relative_to(DEMOS).with_suffix("").as_posix() for p in found]


def pytest_configure(config):
    if REQUIRED and (MAJOR not in (9, 10, 11) or not demo_boards()):
        raise pytest.UsageError("KICAD_REVIEW_REQUIRE_KICAD is set, but there is no kicad-cli of KiCad 9, 10 or 11 "
                                "with its demo projects here")
    missing = [tool for tool in ("kicad-physics", "kicad-spice", "ngspice") if REQUIRED == "1" and not shutil.which(tool)]
    if missing:
        raise pytest.UsageError(f"KICAD_REVIEW_REQUIRE_KICAD is set, but {' and '.join(missing)} cannot be found")


needs_kicad = pytest.mark.skipif(MAJOR not in (9, 10, 11) or not demo_boards(),
                                 reason="no kicad-cli of KiCad 9, 10 or 11 with its demo projects")


@pytest.fixture(scope="session")
def demos():
    """KiCad's own demo folder: only to read from."""
    return DEMOS


@pytest.fixture
def demo(tmp_path):
    """demo('pic_programmer') copies a demo project's folder into this test's own and gives the copy's path."""
    def copy(folder):
        to = tmp_path / Path(folder).name
        shutil.copytree(DEMOS / folder, to, ignore=shutil.ignore_patterns("*.step", "*.stp", "*.wrl", "*.html"))
        for f in to.rglob("*"):
            f.chmod(0o755 if f.is_dir() else 0o644)
        return to
    return copy


@pytest.fixture
def tiny(tmp_path):
    """A copy of the small project in data/tiny: a connector and, on a sheet of its own, a resistor and a LED. KiCad 9, 10
    and 11 find nothing wrong with it."""
    return Path(shutil.copytree(Path(__file__).parent / "data" / "tiny", tmp_path / "tiny"))


def read_page(text):
    """The data that a page holds, as `page.html` put it in."""
    data, heavy = (re.search(rf'<script type="[a-z/]+" id="{name}">(.*?)</script>', text, re.S)[1]
                   for name in ("data", "heavy"))
    return {**json.loads(data), **json.loads(gzip.decompress(base64.b64decode(heavy)))}


def link(path, to):
    """Make a link. Windows does not let everybody do that: the test is skipped then."""
    try:
        path.symlink_to(Path(to), Path(to).is_dir())
    except OSError as e:
        pytest.skip(f"no links on this computer: {e}")


def kicad(*args, ok=(0,)):
    """Run kicad-cli and give what it prints."""
    run = subprocess.run([CLI, *map(str, args)], capture_output=True, text=True)
    assert run.returncode in ok, run.stdout + run.stderr
    return run.stdout
