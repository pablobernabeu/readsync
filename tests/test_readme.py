"""Tests that the quick start of the README runs and prints what it states."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_README = Path(__file__).resolve().parent.parent / "README.md"


def test_the_quick_start_prints_the_stated_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    section = _README.read_text(encoding="utf-8").split("## Quick start")[1]
    code = re.search(r"```python\n(.*?)```", section, re.S)
    stated = re.search(r"```text\n(.*?)```", section, re.S)
    assert code is not None and stated is not None
    monkeypatch.chdir(tmp_path)
    exec(compile(code.group(1), str(_README), "exec"), {})
    assert capsys.readouterr().out == stated.group(1)
