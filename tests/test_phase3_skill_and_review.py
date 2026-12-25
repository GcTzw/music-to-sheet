"""Tests for Phase 3: AI Skill package, install script, export-review bundle, and PyAV probe metadata."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from click.testing import CliRunner

from sheet_song_convert.cli import main as cli_main
from sheet_song_convert.models import save_json
from sheet_song_convert.probe import probe_media
from sheet_song_convert.review import export_review_bundle

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestSkillPackageAndInstaller(unittest.TestCase):
    def test_skill_markdown_has_valid_frontmatter_and_workflow_steps(self) -> None:
        skill_md = REPO_ROOT / "skills" / "sheet-song-convert" / "SKILL.md"
        checklist_md = REPO_ROOT / "skills" / "sheet-song-convert" / "references" / "qa-checklist.md"
        self.assertTrue(skill_md.exists())
        self.assertTrue(checklist_md.exists())

        content = skill_md.read_text(encoding="utf-8")
        self.assertTrue(content.startswith("---\n"))
        self.assertIn("name: sheet-song-convert", content)
        self.assertIn("description:", content)
        for cmd in (
            "sheet-convert probe",
            "sheet-convert extract",
            "sheet-convert score",
            "sheet-convert render",
            "keyboard_debug.png",
        ):
            self.assertIn(cmd, content)

    @unittest.skipIf(sys.platform == "win32", "POSIX bash installer test is skipped on native Windows")
    def test_install_skill_script_copies_and_links_cleanly(self) -> None:
        script = REPO_ROOT / "scripts" / "install-skill.sh"
        self.assertTrue(script.exists())

        with tempfile.TemporaryDirectory() as tmp:
            dest_link = Path(tmp) / "linked_skills"
            proc1 = subprocess.run(
                ["bash", str(script), "--dest", str(dest_link)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc1.returncode, 0, msg=proc1.stderr)
            self.assertTrue((dest_link / "sheet-song-convert" / "SKILL.md").exists())

            dest_copy = Path(tmp) / "copied_skills"
            proc2 = subprocess.run(
                ["bash", str(script), "--copy", "--dest", str(dest_copy)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc2.returncode, 0, msg=proc2.stderr)
            self.assertTrue((dest_copy / "sheet-song-convert" / "SKILL.md").is_file())

    def test_one_click_setup_scripts_exist_and_valid(self) -> None:
        setup_sh = REPO_ROOT / "scripts" / "setup.sh"
        setup_ps1 = REPO_ROOT / "scripts" / "setup.ps1"
        self.assertTrue(setup_sh.exists())
        self.assertTrue(setup_ps1.exists())

        ps1_text = setup_ps1.read_text(encoding="utf-8")
        self.assertIn("unittest discover", ps1_text)
        self.assertIn("transkun", ps1_text)

        if sys.platform != "win32":
            chk = subprocess.run(["bash", "-n", str(setup_sh)], capture_output=True, text=True, check=False)
            self.assertEqual(chk.returncode, 0, msg=chk.stderr)
            hlp = subprocess.run(["bash", str(setup_sh), "--help"], capture_output=True, text=True, check=False)
            self.assertEqual(hlp.returncode, 0, msg=hlp.stderr)
            self.assertIn("--skip-tests", hlp.stdout)


class TestExportReviewBundle(unittest.TestCase):
    def test_export_review_bundle_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            work.mkdir()
            save_json(
                {
                    "engine_used": "transkun",
                    "recommended_key": "A minor",
                    "relative_key_ambiguous": True,
                    "bpm": 96.0,
                    "meter": "4/4",
                    "pickup_beats": 0.0,
                    "top_keys": [
                        {"tonic": "A", "mode": "minor", "score": 0.88, "accidental_ratio": 0.02, "cadence_bonus": 0.14, "leading_tone_bonus": 0.08},
                        {"tonic": "C", "mode": "major", "score": 0.84, "accidental_ratio": 0.04, "cadence_bonus": 0.0, "leading_tone_bonus": 0.0},
                    ],
                },
                work / "analysis.json",
            )
            save_json(
                {
                    "key_label": "A Minor",
                    "meter": "4/4",
                    "bpm": 96.0,
                    "right_hand_notes": 120,
                    "left_hand_notes": 95,
                    "accidental_density": 0.03,
                    "short_note_ratio": 0.02,
                    "extreme_ledger_ratio": 0.01,
                    "wide_span_chords": 0,
                    "warnings": [],
                },
                work / "qa_report.json",
            )
            (work / "score_page-1.png").write_bytes(b"PNG_STUB")
            (work / "keyboard_debug.png").write_bytes(b"PNG_DEBUG_STUB")

            res = export_review_bundle(work_dir=work)
            prompt_path = Path(res.prompt_path)
            zip_path = Path(res.zip_path)  # type: ignore[arg-type]

            self.assertTrue(prompt_path.exists())
            self.assertTrue(zip_path.exists())
            prompt_text = prompt_path.read_text(encoding="utf-8")
            self.assertIn("A minor", prompt_text)
            self.assertIn("sheet-convert score", prompt_text)

            with zipfile.ZipFile(zip_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("REVIEW_PROMPT.md", names)
                self.assertIn("analysis.json", names)
                self.assertIn("qa_report.json", names)
                self.assertIn("score_page-1.png", names)
                self.assertIn("keyboard_debug.png", names)

            # Verify CLI subcommand
            runner = CliRunner()
            cli_res = runner.invoke(cli_main, ["export-review", "--work-dir", str(work), "--no-zip"])
            self.assertEqual(cli_res.exit_code, 0, msg=cli_res.output)
            self.assertIn("REVIEW_PROMPT.md", cli_res.output)


class TestPyAVProbeMetadata(unittest.TestCase):
    def test_probe_mp4_metadata_without_ffprobe(self) -> None:
        from test_phase2_synthesia import _write_synthesia_mp4

        with tempfile.TemporaryDirectory() as tmp:
            mp4 = _write_synthesia_mp4(Path(tmp) / "meta.mp4", [], duration_sec=1.0, fps=15, width=320, height=180)
            res = probe_media(mp4)
            self.assertEqual(res.input_type, "video")
            self.assertTrue(res.has_video)
            self.assertEqual(res.video_width, 320)
            self.assertEqual(res.video_height, 180)
            self.assertIsNotNone(res.duration_sec)
            self.assertGreater(res.duration_sec, 0.5)


if __name__ == "__main__":
    unittest.main()
