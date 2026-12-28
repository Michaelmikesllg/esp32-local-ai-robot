import base64
import re
from typing import Optional
import httpx
from config import OLLAMA_BASE_URL, MAX_HISTORY_TURNS
import storage


VALID_EMOTIONS = {
    "idle",
    "happy",
    "smirk",
    "wink",
    "love",
    "surprised",
    "eyeroll",
    "pout",
    "angry",
    "dizzy",
    "sleep",
    "speaking",
}


def detect_emotion(text: str) -> str:
    """Fallback heuristic to infer one of the playful Style-A expressions from reply text."""
    if any(k in text for k in ("爱你", "喜欢你", "么么", "抱抱", "贴贴", "心动", "比心", "最棒的主人")):
        return "love"
    if any(k in text for k in ("哼", "生气", "讨厌", "气死", "坏蛋", "别惹我", "不理你", "过分")):
        return "angry"
    if any(k in text for k in ("晕", "失败", "崩溃", "出错", "报错", "太复杂", "头大", "听不清", "迷糊")):
        return "dizzy"
    if any(k in text for k in ("无语", "服了", "汗", "真拿你没办法", "翻白眼", "懒得理", "摸鱼", "又来", "好吧好吧")):
        return "eyeroll"
    if any(k in text for k in ("抱歉", "对不起", "委屈", "呜呜", "难过", "可惜", "原谅", "不好意思", "做不到", "看不到")):
        return "pout"
    if any(k in text for k in ("嘿嘿", "得意", "小菜一碟", "妥妥的", "厉害吧", "夸我", "偷偷", "坏笑", "当然是我", "聪明", "机智")):
        return "smirk"
    if any(k in text for k in ("交给我", "没问题", "包在我身上", "搞定", "小意思", "OK", "马上好", "帮你打开", "已经查好")):
        return "wink"
    if any(k in text for k in ("哇", "居然", "震惊", "天呐", "竟然", "原来如此", "惊呆", "没想到", "真的吗")):
        return "surprised"
    if any(k in text for k in ("晚安", "困了", "睡觉", "早点休息", "好梦", "打盹")):
        return "sleep"
    if any(k in text for k in ("哈哈", "开心", "太棒", "你好", "欢迎", "很高兴", "棒棒", "太好了")):
        return "happy"
    return "speaking"


def extract_emotion_tag(raw_text: str) -> tuple[str, str]:
    """Extract leading/inline [emo:xxx] tag chosen by the LLM; return (clean_text, emotion)."""
    text = (raw_text or "").strip()
    chosen = ""
    match = re.search(r"\[emo\s*:\s*([a-zA-Z_]+)\]", text)
    if match:
        cand = match.group(1).strip().lower()
        if cand in VALID_EMOTIONS:
            chosen = cand
        text = re.sub(r"\[emo\s*:\s*[a-zA-Z_]+\]\s*", "", text).strip()
    emotion = chosen if chosen else detect_emotion(text)
    return text, emotion


class OllamaChatEngine:
    def __init__(self, base_url: str = OLLAMA_BASE_URL):
        self.base_url = base_url.rstrip("/")
        self.history: list[dict] = []

    def clear_history(self) -> None:
        self.history.clear()

    def _current_model(self) -> str:
        return storage.load_settings().get("ollama_model", "qwen3-vl:8b-instruct")

    def _current_system_prompt(self) -> str:
        return storage.load_settings().get("system_prompt", "")

    async def check_health(self) -> dict:
        model = self._current_model()
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                resp.raise_for_status()
                models = [m.get("name", "") for m in resp.json().get("models", [])]
                return {
                    "ok": True,
                    "model": model,
                    "model_installed": model in models,
                    "available_models": models,
                }
        except Exception as exc:
            return {"ok": False, "model": model, "error": str(exc), "available_models": []}

    async def chat(
        self,
        user_text: str,
        image_bytes: Optional[bytes] = None,
        image_b64: Optional[str] = None,
    ) -> str:
        model = self._current_model()
        system_prompt = self._current_system_prompt()

        user_msg: dict = {"role": "user", "content": user_text}
        if image_bytes is not None:
            user_msg["images"] = [base64.b64encode(image_bytes).decode("ascii")]
        elif image_b64:
            user_msg["images"] = [image_b64]

        messages = [{"role": "system", "content": system_prompt}]
        messages.extend(self.history[-(MAX_HISTORY_TURNS * 2) :])
        messages.append(user_msg)

        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": 0.7,
                "num_predict": 220,
            },
        }

        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(f"{self.base_url}/api/chat", json=payload)
            resp.raise_for_status()
            data = resp.json()
            reply = data.get("message", {}).get("content", "").strip()
            reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL).strip()

        self.history.append({"role": "user", "content": user_text})
        self.history.append({"role": "assistant", "content": reply})
        if len(self.history) > MAX_HISTORY_TURNS * 2:
            self.history = self.history[-(MAX_HISTORY_TURNS * 2) :]

        return reply
