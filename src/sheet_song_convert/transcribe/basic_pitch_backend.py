"""Spotify Basic Pitch lightweight CPU-friendly transcription backend (ONNX-first)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from .base import BaseTranscriber, TranscribeResult


def has_onnxruntime() -> bool:
    """Return True if onnxruntime is importable."""
    return importlib.util.find_spec("onnxruntime") is not None


def resolve_basic_pitch_onnx_model() -> Path | None:
    """Locate the bundled nmp.onnx model inside basic_pitch if installed."""
    try:
        import basic_pitch

        base = getattr(basic_pitch, "ICASSP_2022_MODEL_PATH", None)
        if base is not None:
            p = Path(str(base))
            if p.suffix == ".onnx" and p.is_file():
                return p
            onnx_sibling = p.with_suffix(".onnx")
            if onnx_sibling.is_file():
                return onnx_sibling
            nmp_candidate = p.parent / "nmp.onnx"
            if nmp_candidate.is_file():
                return nmp_candidate

        pkg_dir = Path(basic_pitch.__file__).resolve().parent
        fallback = pkg_dir / "saved_models" / "icassp_2022" / "nmp.onnx"
        if fallback.is_file():
            return fallback
    except Exception:
        return None
    return None


class BasicPitchTranscriber(BaseTranscriber):
    """Lightweight AMT engine for fast pure-CPU transcription via ONNX Runtime.

    Prefers the bundled ONNX model (`nmp.onnx`) with `onnxruntime` so Python 3.12+
    environments never require legacy TensorFlow dependencies. Disables the
    monophonic `melodia_trick` to preserve polyphonic piano chords & counterpoint.
    """

    name = "basic_pitch"

    def is_available(self) -> bool:
        if importlib.util.find_spec("basic_pitch") is None:
            return False
        return has_onnxruntime() or importlib.util.find_spec("tensorflow") is not None

    def transcribe(self, wav_path: Path, output_midi: Path, device: str = "auto") -> TranscribeResult:
        if not self.is_available():
            raise RuntimeError(
                "Basic Pitch (ONNX) 尚未安裝。請執行：\n"
                '  pip install -e ".[cpu-fast]" && pip install --no-deps "basic-pitch==0.4.0"'
            )

        from basic_pitch.inference import predict

        output_midi.parent.mkdir(parents=True, exist_ok=True)
        onnx_model = resolve_basic_pitch_onnx_model() if has_onnxruntime() else None

        predict_kwargs: dict[str, object] = {
            "melodia_trick": False,
            "minimum_frequency": 27.5,    # Piano A0
            "maximum_frequency": 4186.0,  # Piano C8
        }
        if onnx_model is not None:
            predict_kwargs["model_or_model_path"] = onnx_model

        _model_output, midi_data, _note_events = predict(str(wav_path.resolve()), **predict_kwargs)
        midi_data.write(str(output_midi))
        engine_label = "basic_pitch_onnx" if onnx_model is not None else self.name
        return TranscribeResult(midi_path=output_midi, engine_name=engine_label, device="cpu")
