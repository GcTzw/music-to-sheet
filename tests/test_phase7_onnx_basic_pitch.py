"""Phase 7 tests: ONNX-first Basic Pitch pure-CPU backend, probe flags, and pyproject safety."""

from __future__ import annotations

import sys
import tempfile
import tomllib
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sheet_song_convert.probe import detect_hardware
from sheet_song_convert.transcribe.base import get_transcriber
from sheet_song_convert.transcribe.basic_pitch_backend import (
    BasicPitchTranscriber,
    resolve_basic_pitch_onnx_model,
)


class TestPhase7OnnxBasicPitch(unittest.TestCase):
    def test_pyproject_cpu_fast_uses_onnxruntime_without_tensorflow(self) -> None:
        pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        cpu_fast = data["project"]["optional-dependencies"]["cpu-fast"]
        joined = " ".join(cpu_fast).lower()
        self.assertIn("onnxruntime", joined)
        self.assertNotIn("tensorflow", joined)
        # basic-pitch must be installed with --no-deps so pip never pulls legacy TensorFlow
        self.assertNotIn("basic-pitch", joined)

    def test_is_available_requires_runtime(self) -> None:
        tx = BasicPitchTranscriber()

        def fake_find_spec(name: str):
            return object() if name == "basic_pitch" else None

        with mock.patch("importlib.util.find_spec", side_effect=fake_find_spec):
            # basic_pitch installed alone without onnxruntime or tensorflow -> False
            self.assertFalse(tx.is_available())

        def fake_find_spec_onnx(name: str):
            return object() if name in ("basic_pitch", "onnxruntime") else None

        with mock.patch("importlib.util.find_spec", side_effect=fake_find_spec_onnx):
            self.assertTrue(tx.is_available())

    def test_resolve_onnx_model_and_transcribe_uses_polyphonic_piano_settings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            onnx_file = tmp_dir / "nmp.onnx"
            onnx_file.write_bytes(b"fake-onnx")
            wav_file = tmp_dir / "piano.wav"
            wav_file.write_bytes(b"RIFF")
            out_midi = tmp_dir / "out.mid"

            captured_kwargs: dict[str, object] = {}

            class _FakeMidi:
                def write(self, path: str) -> None:
                    Path(path).write_bytes(b"MThd")

            def _fake_predict(audio_path: str, **kwargs):
                captured_kwargs["audio_path"] = audio_path
                captured_kwargs.update(kwargs)
                return {}, _FakeMidi(), []

            fake_bp = types.ModuleType("basic_pitch")
            fake_bp.ICASSP_2022_MODEL_PATH = str(tmp_dir / "nmp")  # sibling nmp.onnx
            fake_bp.__file__ = str(tmp_dir / "__init__.py")
            fake_inf = types.ModuleType("basic_pitch.inference")
            fake_inf.predict = _fake_predict

            with (
                mock.patch.dict(sys.modules, {"basic_pitch": fake_bp, "basic_pitch.inference": fake_inf}),
                mock.patch(
                    "importlib.util.find_spec",
                    side_effect=lambda n: object() if n in ("basic_pitch", "onnxruntime") else None,
                ),
            ):
                resolved = resolve_basic_pitch_onnx_model()
                self.assertEqual(resolved, onnx_file)

                tx = BasicPitchTranscriber()
                res = tx.transcribe(wav_path=wav_file, output_midi=out_midi, device="cpu")
                self.assertEqual(res.engine_name, "basic_pitch_onnx")
                self.assertEqual(res.device, "cpu")
                self.assertTrue(out_midi.exists())
                self.assertEqual(captured_kwargs["melodia_trick"], False)
                self.assertEqual(captured_kwargs["minimum_frequency"], 27.5)
                self.assertEqual(captured_kwargs["maximum_frequency"], 4186.0)
                self.assertEqual(captured_kwargs["model_or_model_path"], onnx_file)

    def test_cpu_fast_profile_selects_basic_pitch_when_available(self) -> None:
        with mock.patch.object(BasicPitchTranscriber, "is_available", return_value=True):
            chosen = get_transcriber(engine="auto", profile="cpu-fast")
            self.assertEqual(chosen.name, "basic_pitch")

    def test_detect_hardware_exposes_basic_pitch_onnx_flags(self) -> None:
        hw = detect_hardware()
        self.assertIn("has_basic_pitch", hw)
        self.assertIn("has_basic_pitch_onnx", hw)
        self.assertIn("basic_pitch_onnx", hw["backends"])
        self.assertIn("onnxruntime", hw["backends"])


if __name__ == "__main__":
    unittest.main()
