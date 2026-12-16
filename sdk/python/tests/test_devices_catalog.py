"""CI validation test ensuring every devices/<id>/device.md and SKILL.md stays 100% valid."""

from __future__ import annotations

from pathlib import Path

from bhms.bridges.skills import SkillRegistry, validate_device_skill_md
from bhms.runtime.manuals import ManualDocument, validate_device_md

REPO_ROOT = Path(__file__).resolve().parents[3]
DEVICES_DIR = REPO_ROOT / "devices"


def test_all_repo_device_manuals_and_skills_valid():
    assert DEVICES_DIR.is_dir()
    dirs = sorted(p for p in DEVICES_DIR.iterdir() if p.is_dir())
    assert len(dirs) >= 32
    for d in dirs:
        md = d / "device.md"
        sk = d / "SKILL.md"
        assert md.is_file(), f"missing {md}"
        assert sk.is_file(), f"missing {sk}"
        md_text = md.read_text(encoding="utf-8")
        sk_text = sk.read_text(encoding="utf-8")
        assert validate_device_md(md_text) == [], f"{md} validation failed"
        assert validate_device_skill_md(sk_text) == [], f"{sk} validation failed"
        doc = ManualDocument.from_file(md)
        assert doc.format == "device.md/1.0"
        assert "overview" in doc.sections and "shutdown_and_stop" in doc.sections

    reg = SkillRegistry(DEVICES_DIR)
    skills = reg.list_skills()
    assert len(skills) == len(dirs)
    assert reg.load("drone-1") is not None
    assert reg.load("bhms-universal-1") is not None
