from pathlib import Path
import os

BASE_DIR = Path(__file__).resolve().parent
MODELS_DIR = BASE_DIR / "models"
TTS_MODEL_DIR = MODELS_DIR / "tts" / "vits-melo-tts-zh_en"
ASR_SENSEVOICE_DIR = MODELS_DIR / "asr" / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
ASR_MODEL_DIR = MODELS_DIR / "asr" / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"

HOST = os.getenv("CHATBOT_HOST", "0.0.0.0")
PORT = int(os.getenv("CHATBOT_PORT", "8000"))

# Local Ollama configuration
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3-vl:8b-instruct")

# ASR configuration (faster-whisper)
WHISPER_MODEL_SIZE = os.getenv("WHISPER_MODEL_SIZE", "small")
WHISPER_LANGUAGE = os.getenv("WHISPER_LANGUAGE", "zh")

# Audio format shared between ESP32-S3 and server
AUDIO_SAMPLE_RATE = 16000
AUDIO_CHANNELS = 1
AUDIO_SAMPLE_WIDTH = 2  # 16-bit signed PCM

# Conversation settings
MAX_HISTORY_TURNS = 8
SYSTEM_PROMPT = (
    "你叫小唛，是一个运行在主人桌面上的可爱本地 AI 语音助手（ESP32 桌宠机器人）。"
    "请用自然、亲切、简短的中文口语回复，一般控制在 1 到 3 句话以内。"
    "不要输出 Markdown 格式符号（如星号、井号、代码块或列表符号），"
    "因为你的回复会被直接朗读出来。"
)

# Voice wake-up settings ("你好，小唛" + homophones for high recall)
WAKE_WORD_ALIASES = (
    "你好小唛",
    "小唛",
    "你好小麦",
    "小麦",
    "你好小迈",
    "小迈",
    "你好小卖",
    "小卖",
    "你好小脉",
    "小脉",
    "你好小骂",
    "小骂",
    "你好小马",
    "小马",
    "你好小妹",
    "小妹",
)
WAKE_ACTIVE_SECONDS = 45.0  # Stay awake for continuous chat after wake word

# Keywords that trigger camera capture on ESP32-S3-CAM when user speaks
VISION_TRIGGER_KEYWORDS = (
    "看看",
    "瞧瞧",
    "看下",
    "看一下",
    "看见",
    "看到",
    "这是什么",
    "手里",
    "面前",
    "拍照",
    "拍一张",
    "画面",
    "识别一下",
)
