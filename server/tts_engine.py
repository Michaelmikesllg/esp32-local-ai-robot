import io
import logging
import os
import re
import wave
from pathlib import Path
import numpy as np
import sherpa_onnx
from config import TTS_MODEL_DIR, AUDIO_SAMPLE_RATE

logger = logging.getLogger(__name__)


class SherpaTTSEngine:
    def __init__(self, model_dir: Path = TTS_MODEL_DIR):
        self.model_dir = Path(model_dir)
        self.tts = None
        self.native_sample_rate = 44100
        self._pcm_cache: dict[tuple[str, int, float, int], bytes] = {}

    def is_model_present(self) -> bool:
        return (self.model_dir / "model.onnx").exists() and (self.model_dir / "tokens.txt").exists()

    def load(self) -> None:
        if self.tts is not None:
            return
        if not self.is_model_present():
            raise FileNotFoundError(
                f"Sherpa-ONNX Chinese TTS model not found in {self.model_dir}. "
                "Please run download_models.py first."
            )

        lexicon = self.model_dir / "lexicon.txt"
        rule_fsts = [
            name for name in ("phone.fst", "date.fst", "number.fst")
            if (self.model_dir / name).exists()
        ]

        # Use relative filenames inside model_dir to avoid Windows C++ non-ASCII path issues in kaldifst
        prev_cwd = os.getcwd()
        try:
            os.chdir(self.model_dir)
            vits_config = sherpa_onnx.OfflineTtsVitsModelConfig(
                model="model.onnx",
                lexicon="lexicon.txt" if lexicon.exists() else "",
                tokens="tokens.txt",
            )
            tts_config = sherpa_onnx.OfflineTtsConfig(
                model=sherpa_onnx.OfflineTtsModelConfig(
                    vits=vits_config,
                    num_threads=4,
                    debug=False,
                    provider="cpu",
                ),
                rule_fsts=",".join(rule_fsts),
                max_num_sentences=2,
            )
            if not tts_config.validate():
                raise ValueError("Invalid sherpa-onnx OfflineTtsConfig.")

            logger.info("Loading sherpa-onnx Chinese TTS from %s...", self.model_dir)
            self.tts = sherpa_onnx.OfflineTts(tts_config)
        finally:
            os.chdir(prev_cwd)

        self.native_sample_rate = self.tts.sample_rate
        logger.info("Sherpa-ONNX TTS ready (native sample rate: %d Hz)", self.native_sample_rate)

    def synthesize_pcm16(
        self,
        text: str,
        target_sample_rate: int = AUDIO_SAMPLE_RATE,
        speed: float = 1.0,
        sid: int = 0,
    ) -> bytes:
        # Never speak debug/tool tags or markdown symbols
        clean_text = re.sub(r"\[工具[^\]]*\]", "", text)
        clean_text = re.sub(r"\[tool[^\]]*\]", "", clean_text, flags=re.IGNORECASE)
        clean_text = re.sub(r"[*#`~_]+", "", clean_text).strip()
        if not clean_text:
            return b""
        cache_key = (clean_text, target_sample_rate, round(speed, 2), sid)
        cached = self._pcm_cache.get(cache_key)
        if cached is not None:
            return cached

        self.load()
        audio = self.tts.generate(clean_text, sid=sid, speed=speed)
        samples = np.array(audio.samples, dtype=np.float32)
        sr = audio.sample_rate

        if sr != target_sample_rate and len(samples) > 0:
            new_len = int(round(len(samples) * target_sample_rate / sr))
            x_old = np.linspace(0.0, 1.0, len(samples), endpoint=False)
            x_new = np.linspace(0.0, 1.0, new_len, endpoint=False)
            samples = np.interp(x_new, x_old, samples).astype(np.float32)

        samples = np.clip(samples, -1.0, 1.0)
        pcm16 = (samples * 32767.0).astype(np.int16)
        raw = pcm16.tobytes()
        if len(clean_text) <= 32:
            if len(self._pcm_cache) >= 128:
                self._pcm_cache.pop(next(iter(self._pcm_cache)))
            self._pcm_cache[cache_key] = raw
        return raw

    def synthesize_wav_bytes(self, text: str, speed: float = 1.0, sid: int = 0) -> bytes:
        pcm = self.synthesize_pcm16(text, target_sample_rate=AUDIO_SAMPLE_RATE, speed=speed, sid=sid)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(AUDIO_SAMPLE_RATE)
            wf.writeframes(pcm)
        return buf.getvalue()
