"""Tests that the citation and build metadata agree with the package."""

from __future__ import annotations

import re
from pathlib import Path

from packaging.version import Version

import readsync

_ROOT = Path(__file__).resolve().parent.parent
_CITATION = _ROOT / "CITATION.cff"
_PYPROJECT = _ROOT / "pyproject.toml"


def test_citation_gives_the_package_version_or_the_release_before_it() -> None:
    match = re.search(r"^version:\s*(\S+)\s*$", _CITATION.read_text(encoding="utf-8"), re.M)
    assert match is not None
    cited = match.group(1).strip("'\"")
    version = readsync.__version__
    if Version(version).is_devrelease:
        # Between releases, CITATION.cff gives the last release.
        assert Version(version) > Version(cited)
    else:
        assert version == cited


def test_the_build_reads_the_version_that_the_package_reports() -> None:
    from readsync import _version

    table = re.search(
        r'^\[tool\.hatch\.version\]\s+path\s*=\s*"([^"]+)"',
        _PYPROJECT.read_text(encoding="utf-8"),
        re.M,
    )
    assert table is not None
    source = (_ROOT / table.group(1)).read_text(encoding="utf-8")
    defined = re.search(r'^__version__\s*=\s*"([^"]+)"', source, re.M)
    assert defined is not None
    assert defined.group(1) == _version.__version__ == readsync.__version__
