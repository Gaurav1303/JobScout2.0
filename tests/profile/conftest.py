from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml

from .docgen import write_docx, write_pdf

GOLDEN = Path(__file__).parent / "golden"
NAMES = sorted(p.stem for p in GOLDEN.glob("*.txt"))


@dataclass
class Golden:
    name: str
    text: str
    expected: dict

    def write(self, directory: Path) -> Path:
        fmt = self.expected.get("format", "txt")
        target = directory / f"{self.name}.{fmt}"
        if fmt == "pdf":
            return write_pdf(target, self.text)
        if fmt == "docx":
            return write_docx(target, self.text)
        target.write_text(self.text)
        return target


def load_golden(name: str) -> Golden:
    return Golden(name, (GOLDEN / f"{name}.txt").read_text(), yaml.safe_load((GOLDEN / f"{name}.yaml").read_text()))


@pytest.fixture(params=NAMES)
def golden(request) -> Golden:
    return load_golden(request.param)
