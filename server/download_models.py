import tarfile
from pathlib import Path
import httpx
from config import MODELS_DIR, TTS_MODEL_DIR, ASR_SENSEVOICE_DIR

SHERPA_TTS_URLS = [
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/vits-melo-tts-zh_en.tar.bz2",
]

SHERPA_SENSEVOICE_URLS = [
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2",
]


def _download_and_extract(urls: list[str], target_dir: Path, parent_dir: Path, archive_name: str, check_file: str) -> Path:
    if (target_dir / check_file).exists():
        print(f"[OK] Model already exists at {target_dir}")
        return target_dir

    parent_dir.mkdir(parents=True, exist_ok=True)
    archive_path = parent_dir / archive_name

    last_err = None
    for url in urls:
        try:
            print(f"[Downloading] {url} ...", flush=True)
            with httpx.Client(follow_redirects=True, timeout=300.0) as client:
                with client.stream("GET", url) as resp:
                    resp.raise_for_status()
                    total = int(resp.headers.get("content-length", 0))
                    got = 0
                    last_pct = -1
                    with open(archive_path, "wb") as f:
                        for chunk in resp.iter_bytes(chunk_size=131072):
                            f.write(chunk)
                            got += len(chunk)
                            if total > 0:
                                pct = int(got * 100 / total)
                                if pct >= last_pct + 20:
                                    print(f"  Progress: {pct}% ({got/1024/1024:.1f}/{total/1024/1024:.1f} MB)", flush=True)
                                    last_pct = pct
            if archive_path.stat().st_size > 1_000_000:
                print(f"[OK] Downloaded ({archive_path.stat().st_size / 1024 / 1024:.1f} MB)", flush=True)
                break
        except Exception as exc:
            last_err = exc
            print(f"[WARN] Failed from {url}: {exc}", flush=True)
            if archive_path.exists():
                archive_path.unlink()
    else:
        raise RuntimeError(f"Failed to download {archive_name}: {last_err}")

    print(f"[Extracting] {archive_path} -> {parent_dir} ...", flush=True)
    with tarfile.open(archive_path, "r:bz2") as tar:
        tar.extractall(path=parent_dir)

    archive_path.unlink(missing_ok=True)
    print(f"[OK] Ready at {target_dir}", flush=True)
    return target_dir


def download_sherpa_tts() -> Path:
    return _download_and_extract(
        SHERPA_TTS_URLS, TTS_MODEL_DIR, MODELS_DIR / "tts", "vits-melo-tts-zh_en.tar.bz2", "model.onnx"
    )


def download_sensevoice_asr() -> Path:
    return _download_and_extract(
        SHERPA_SENSEVOICE_URLS,
        ASR_SENSEVOICE_DIR,
        MODELS_DIR / "asr",
        "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2",
        "model.int8.onnx",
    )


if __name__ == "__main__":
    download_sherpa_tts()
    download_sensevoice_asr()
