import io
import logging
import os
import wave
from pathlib import Path
import numpy as np
import sherpa_onnx
from faster_whisper import WhisperModel
from config import (
    ASR_SENSEVOICE_DIR,
    AUDIO_SAMPLE_RATE,
    WHISPER_LANGUAGE,
    WHISPER_MODEL_SIZE,
)

logger = logging.getLogger(__name__)


class ASREngine:
    def __init__(self, model_size: str = WHISPER_MODEL_SIZE):
        self.model_size = model_size
        self.sensevoice_dir = Path(ASR_SENSEVOICE_DIR)
        self.sv_recognizer = None
        self.whisper_model = None
        self.device = "unknown"

    def _sensevoice_model_file(self) -> str | None:
        for fname in ("model.int8.onnx", "model.onnx"):
            if (self.sensevoice_dir / fname).exists():
                return fname
        return None

    def is_sensevoice_present(self) -> bool:
        return self._sensevoice_model_file() is not None and (
            self.sensevoice_dir / "tokens.txt"
        ).exists()

    def _load_sensevoice(self) -> None:
        if self.sv_recognizer is not None:
            return
        model_file = self._sensevoice_model_file()
        prev_cwd = os.getcwd()
        try:
            os.chdir(self.sensevoice_dir)
            logger.info("Loading Sherpa-ONNX SenseVoiceSmall (%s) from %s...", model_file, self.sensevoice_dir)
            self.sv_recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=model_file,
                tokens="tokens.txt",
                num_threads=4,
                use_itn=True,
                language="zh",
                debug=False,
            )
            self.device = f"SenseVoiceSmall ({model_file})"
            logger.info("ASR ready on %s", self.device)
        finally:
            os.chdir(prev_cwd)

    def _load_whisper(self, force_cpu: bool = False) -> None:
        if self.whisper_model is not None and not force_cpu:
            return
        candidates = (("cpu", "int8"),) if force_cpu else (("cuda", "float16"), ("cpu", "int8"))
        for device, compute_type in candidates:
            try:
                logger.info("Loading faster-whisper (%s) on %s (%s)...", self.model_size, device, compute_type)
                self.whisper_model = WhisperModel(self.model_size, device=device, compute_type=compute_type)
                self.device = f"whisper-{device}/{compute_type}"
                logger.info("ASR ready on %s", self.device)
                return
            except Exception as exc:
                logger.warning("Failed to load faster-whisper on %s: %s", device, exc)
        raise RuntimeError("Unable to initialize faster-whisper on either CUDA or CPU.")

    @property
    def model(self):
        return self.sv_recognizer or self.whisper_model

    def _run_whisper(self, audio_f32: np.ndarray) -> str:
        segments, _ = self.whisper_model.transcribe(
            audio_f32,
            language=WHISPER_LANGUAGE,
            beam_size=1,
            vad_filter=True,
            initial_prompt="以下是普通话日常对话，唤醒词是：你好，小唛。",
        )
        return "".join(seg.text for seg in segments).strip()

    def transcribe_pcm16(self, pcm_bytes: bytes, sample_rate: int = AUDIO_SAMPLE_RATE) -> str:
        if not pcm_bytes:
            return ""
        audio_i16 = np.frombuffer(pcm_bytes, dtype=np.int16)
        audio_f32 = audio_i16.astype(np.float32) / 32768.0

        # Resample to 16kHz if needed
        if sample_rate != 16000 and len(audio_f32) > 0:
            new_len = int(round(len(audio_f32) * 16000 / sample_rate))
            x_old = np.linspace(0.0, 1.0, len(audio_f32), endpoint=False)
            x_new = np.linspace(0.0, 1.0, new_len, endpoint=False)
            audio_f32 = np.interp(x_new, x_old, audio_f32).astype(np.float32)

        # Prefer SenseVoiceSmall (ultra-fast & high Chinese accuracy)
        if self.is_sensevoice_present():
            self._load_sensevoice()
            stream = self.sv_recognizer.create_stream()
            stream.accept_waveform(16000, audio_f32)
            self.sv_recognizer.decode_stream(stream)
            return stream.result.text.strip()

        # Fallback to faster-whisper
        self._load_whisper()
        try:
            return self._run_whisper(audio_f32)
        except RuntimeError as exc:
            if self.device.startswith("whisper-cuda") and (
                "cublas" in str(exc).lower() or "cuda" in str(exc).lower()
            ):
                logger.warning("CUDA runtime DLL unavailable (%s); falling back to CPU int8.", exc)
                self._load_whisper(force_cpu=True)
                return self._run_whisper(audio_f32)
            raise

    def transcribe_wav_bytes(self, wav_bytes: bytes) -> str:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            sr = wf.getframerate()
            channels = wf.getnchannels()
            pcm = wf.readframes(wf.getnframes())
        if channels > 1:
            arr = np.frombuffer(pcm, dtype=np.int16).reshape(-1, channels)
            pcm = arr.mean(axis=1).astype(np.int16).tobytes()
        return self.transcribe_pcm16(pcm, sample_rate=sr)
