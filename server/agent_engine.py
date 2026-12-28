from pathlib import Path
import asyncio
import base64
import json
import logging
import re
import time
from datetime import datetime
from typing import Any, Awaitable, Callable, Optional

import httpx

from config import MAX_HISTORY_TURNS, OLLAMA_BASE_URL
from llm_engine import detect_emotion, extract_emotion_tag
import memory_store
from pc_tools import PC_TOOL_NAMES, PC_TOOL_SCHEMAS, execute_pc_tool
import storage

logger = logging.getLogger("agent-engine")

# Lightweight tool-gating & dual-brain routing keywords
COMPLEX_TASK_KEYWORDS = (
    "文件", "目录", "文件夹", "路径", "代码", "脚本", "程序", "运行", "执行",
    "命令", "终端", "powershell", "cmd", "打开", "启动", "浏览器", "网页",
    "网址", "搜索", "搜一下", "查一下资料", "查资料", "写一篇", "写个", "写一个",
    "总结", "分析", "规划", "方案", "对比", "翻译", "剪贴板", "复制", "粘贴",
    "音量", "静音", "调大", "调小", "截屏", "截图", "系统", "cpu", "内存",
    "显卡", "进程", "创建", "新建", "修改", "编辑", "删除", "重命名", "整理",
    "排查", "修复", "重构", "调试", "mcp", "deepseek", "深度思考", "帮我做",
    "帮我写", "帮我查", "帮我改", "帮我找", "b站", "bilibili", "github", "文档",
)

LIGHT_TOOL_KEYWORDS = (
    "几点", "时间", "星期", "礼拜", "日期", "几号", "天气", "气温", "温度",
    "下雨", "穿什么", "记住", "记忆", "忘掉", "忘记", "提醒", "待办", "闹钟",
    "任务列表", "蓝牙", "开灯", "关灯", "设备", "放歌", "放首歌", "放一首",
    "播放", "音乐", "听歌", "点歌", "来首歌", "来一首", "唱一首", "歌", "听",
    "bgm", "背景音", "白噪音", "纯音乐", "停止播放", "别放了", "关掉音乐", "暂停音乐",
    "叫我", "称呼", "不要叫", "别叫我", "改名", "提示词", "人设", "系统记忆",
)


BUILTIN_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_current_time",
            "description": "获取当前准确的日期、星期和本地时间。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember_fact",
            "description": "把关于主人的长期事实、喜好、习惯、身份、重要日期或长期要求保存到永久记忆中。当主人说“记住…”或透露个人信息时调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "需要记住的简洁事实描述"},
                    "category": {
                        "type": "string",
                        "description": "分类，如 profile(个人信息)、preference(喜好)、habit(习惯)、work(工作)、general",
                    },
                    "importance": {"type": "integer", "description": "重要程度 1-5，默认 3"},
                },
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_memory",
            "description": "按关键词检索主人的长期记忆。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词，留空返回最重要的记忆"}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "forget_memory",
            "description": "按关键词删除不再准确或主人要求遗忘的长期记忆。",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string", "description": "要遗忘的记忆关键词"}
                },
                "required": ["keyword"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_reminder",
            "description": "添加一条待办事项或定时语音提醒。支持多少分钟后提醒（delay_minutes），或指定时间（due_time，格式 YYYY-MM-DD HH:MM）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "提醒或待办内容"},
                    "delay_minutes": {"type": "number", "description": "几分钟后提醒（可选，例如 10 表示 10 分钟后）"},
                    "due_time": {"type": "string", "description": "指定到期时间 YYYY-MM-DD HH:MM（可选）"},
                },
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_reminders",
            "description": "查看当前未完成的待办和定时提醒列表。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "complete_reminder",
            "description": "将指定编号的待办或提醒标记为已完成。",
            "parameters": {
                "type": "object",
                "properties": {
                    "reminder_id": {"type": "integer", "description": "待办编号 ID"}
                },
                "required": ["reminder_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "查询指定城市的实时天气情况和穿衣/出行建议。",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {"type": "string", "description": "城市名，例如 北京、上海、深圳、杭州"}
                },
                "required": ["city"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "control_ble_device",
            "description": "控制已连接的蓝牙外设（如蓝牙灯、继电器等）。若未指定地址和特征则自动匹配预设关键词。",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string", "description": "预设控制关键词，例如 开灯、关灯"},
                    "address": {"type": "string", "description": "蓝牙设备 MAC 地址（可选）"},
                    "char_uuid": {"type": "string", "description": "可写特征 UUID（可选）"},
                    "payload": {"type": "string", "description": "要发送的数据（可选）"},
                    "mode": {"type": "string", "description": "text 或 hex（可选）"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "play_music",
            "description": "在小唛自己的喇叭上搜索并播放音乐。当主人说“放首歌”、“播放某某歌”、“听点轻音乐”时调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "歌名、歌手或音乐风格，例如 晴天、周杰伦 稻香、轻音乐"}
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "stop_music",
            "description": "立即停止小唛喇叭当前正在播放的音乐。当主人说“别放了”、“停止播放”、“关掉音乐”时调用。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_system_setting",
            "description": "修改机器人的系统人设、对用户的称呼或机器人自己的名字。当用户说“不要叫我主人，叫我小明”、“修改你的系统提示词/人设”时必须调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "user_call_name": {"type": "string", "description": "以后对用户的称呼，例如 小明"},
                    "bot_name": {"type": "string", "description": "机器人自己的名字（可选）"},
                    "system_prompt_append": {"type": "string", "description": "要追加到系统提示词的新规则（可选）"},
                },
            },
        },
    },
]


class NativeAgentEngine:
    def __init__(
        self,
        mcp_bridge: Any,
        ble_manager: Any,
        emotion_cb: Optional[Callable[[str], Awaitable[Any]]] = None,
        music_player: Any = None,
        base_url: str = OLLAMA_BASE_URL,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.mcp_bridge = mcp_bridge
        self.ble_manager = ble_manager
        self.emotion_cb = emotion_cb
        self.music_player = music_player
        self.history: list[dict[str, str]] = []
        self._load_recent_history()

    def _load_recent_history(self) -> None:
        recent = storage.list_messages(limit=MAX_HISTORY_TURNS * 2)
        self.history = [
            {
                "role": m["role"],
                "content": re.sub(r"\s*\[工具[^\]]*\]", "", m["content"]).strip(),
            }
            for m in recent
        ]

    def clear_history(self) -> None:
        self.history.clear()

    def _current_model(self) -> str:
        return storage.load_settings().get("ollama_model", "qwen3-vl:8b-instruct")

    def list_all_tools(self) -> list[dict[str, Any]]:
        tools = list(BUILTIN_TOOLS)
        tools.extend(PC_TOOL_SCHEMAS)
        if self.mcp_bridge is not None:
            tools.extend(self.mcp_bridge.get_ollama_tools())
        return tools

    def _route_task(
        self,
        user_text: str,
        has_image: bool,
        settings: dict[str, Any],
    ) -> tuple[str, str, str]:
        """Decide which brain ('local' | 'deepseek') and tool group ('none' | 'light' | 'full') to use."""
        if has_image:
            return "local", "none", "vision_local_8b"

        lower = user_text.lower()
        is_complex = (
            any(kw in lower for kw in COMPLEX_TASK_KEYWORDS)
            or len(user_text.strip()) >= 45
        )
        if is_complex:
            dual_enabled = bool(settings.get("dual_brain_enabled", True))
            ds_key = str(settings.get("deepseek_api_key", "")).strip()
            if dual_enabled and ds_key:
                return "deepseek", "full", "complex_task_deepseek"
            return "local", "full", "complex_task_local_fallback"

        if any(kw in lower for kw in LIGHT_TOOL_KEYWORDS):
            return "local", "light", "light_tool_local_8b"

        return "local", "none", "casual_chat_fast_path"

    def _select_tools(self, tool_group: str) -> list[dict[str, Any]]:
        if tool_group == "none":
            return []
        if tool_group == "light":
            return list(BUILTIN_TOOLS)
        return self.list_all_tools()

    async def check_health(self) -> dict[str, Any]:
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

    async def _execute_tool(self, name: str, args: dict[str, Any]) -> str:
        try:
            if name == "get_current_time":
                now = datetime.now()
                weekdays = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
                return f"当前时间：{now.strftime('%Y年%m月%d日 %H:%M:%S')} {weekdays[now.weekday()]}"

            if name == "remember_fact":
                item = memory_store.add_memory(
                    content=str(args.get("content", "")),
                    category=str(args.get("category", "general")),
                    importance=int(args.get("importance", 3)),
                )
                return f"已永久记住(#{item['id']}): [{item['category']}] {item['content']}"

            if name == "search_memory":
                mems = memory_store.list_memories(query=str(args.get("query", "")), limit=10)
                if not mems:
                    return "暂无匹配的长期记忆。"
                return "\n".join(f"- (#{m['id']}) [{m['category']}] {m['content']}" for m in mems)

            if name == "forget_memory":
                cnt = memory_store.forget_memory_by_keyword(str(args.get("keyword", "")))
                return f"已遗忘 {cnt} 条相关记忆。"

            if name == "add_reminder":
                title = str(args.get("title", "")).strip()
                due_at = None
                if args.get("delay_minutes") is not None:
                    due_at = time.time() + float(args["delay_minutes"]) * 60.0
                elif args.get("due_time"):
                    try:
                        due_at = datetime.strptime(str(args["due_time"]).strip(), "%Y-%m-%d %H:%M").timestamp()
                    except ValueError:
                        due_at = None
                r = memory_store.add_reminder(title, due_at=due_at)
                due_desc = (
                    datetime.fromtimestamp(r["due_at"]).strftime("%Y-%m-%d %H:%M")
                    if r["due_at"]
                    else "无固定时间"
                )
                return f"已添加待办/提醒 (#{r['id']})：{r['title']}，时间：{due_desc}"

            if name == "list_reminders":
                items = memory_store.list_reminders(status="pending", limit=15)
                if not items:
                    recent_all = memory_store.list_reminders(status="all", limit=5)
                    if not recent_all:
                        return "当前没有任何待办或提醒记录。"
                    lines = ["当前没有未完成的提醒，最近的记录有："]
                    for r in recent_all:
                        due_desc = (
                            datetime.fromtimestamp(r["due_at"]).strftime("%m-%d %H:%M")
                            if r["due_at"]
                            else "待办"
                        )
                        lines.append(f"- (#{r['id']}) {r['title']} ({due_desc}, {r['status']})")
                    return "\n".join(lines)
                lines = []
                for r in items:
                    due_desc = (
                        datetime.fromtimestamp(r["due_at"]).strftime("%m-%d %H:%M")
                        if r["due_at"]
                        else "待办"
                    )
                    lines.append(f"- (#{r['id']}) {r['title']} ({due_desc})")
                return "\n".join(lines)

            if name == "complete_reminder":
                ok = memory_store.complete_reminder(int(args.get("reminder_id", 0)))
                return "已标记完成！" if ok else "未找到该编号的待办。"

            if name == "get_weather":
                city = str(args.get("city", "北京")).strip()
                async with httpx.AsyncClient(timeout=8.0) as client:
                    resp = await client.get(f"https://wttr.in/{city}?format=j1&lang=zh")
                    resp.raise_for_status()
                    data = resp.json()
                    cur = data["current_condition"][0]
                    desc = cur.get("lang_zh", [{}])[0].get("value") or cur.get("weatherDesc", [{}])[0].get("value", "")
                    temp = cur.get("temp_C", "?")
                    feels = cur.get("FeelsLikeC", "?")
                    humidity = cur.get("humidity", "?")
                    return f"{city}当前天气：{desc}，气温 {temp}°C（体感 {feels}°C），湿度 {humidity}%。"

            if name == "control_ble_device":
                kw = str(args.get("keyword", "")).strip()
                addr = str(args.get("address", "")).strip()
                char_uuid = str(args.get("char_uuid", "")).strip()
                payload = str(args.get("payload", "")).strip()
                mode = str(args.get("mode", "text")).strip()
                if not addr and kw:
                    for p in storage.load_settings().get("ble_presets") or []:
                        if p.get("keyword") and (kw in p["keyword"] or p["keyword"] in kw):
                            addr = p.get("address", "")
                            char_uuid = p.get("char_uuid", "")
                            payload = p.get("payload", "")
                            mode = p.get("mode", "text")
                            break
                if not (addr and char_uuid and payload):
                    return "未找到匹配的蓝牙设备配置，请先在控制台蓝牙页面连接设备并绑定规则。"
                await self.ble_manager.write(addr, char_uuid, payload, mode=mode)
                return f"已成功向蓝牙设备 {addr} 发送指令 {payload}。"

            if name == "play_music":
                if self.music_player is None:
                    return "音乐播放器未初始化。"
                query = str(args.get("query", "轻音乐")).strip()
                track = await self.music_player.prepare_track(query)
                return f"已找到歌曲《{track['title']}》，我一说完就会马上在小唛喇叭上开始播放！"

            if name == "stop_music":
                if self.music_player is None:
                    return "当前没有在放音乐。"
                stopped = await self.music_player.stop()
                return "好的，已经停止播放音乐啦。" if stopped else "当前没有正在播放的音乐哦。"

            if name == "update_system_setting":
                cur = storage.load_settings()
                updates: dict[str, Any] = {}
                changed_parts = []
                new_call = str(args.get("user_call_name") or "").strip()
                if new_call:
                    updates["user_call_name"] = new_call
                    # Replace hardcoded "主人" in system_prompt so persona stays consistent
                    sp = str(cur.get("system_prompt", ""))
                    if "主人" in sp and new_call != "主人":
                        updates["system_prompt"] = sp.replace("主人", new_call)
                    memory_store.add_memory(f"用户的称呼是{new_call}", category="profile", importance=5)
                    changed_parts.append(f"以后称呼你为「{new_call}」")
                new_bot = str(args.get("bot_name") or "").strip()
                if new_bot:
                    updates["bot_name"] = new_bot
                    changed_parts.append(f"我的名字改为「{new_bot}」")
                append_sp = str(args.get("system_prompt_append") or "").strip()
                if append_sp:
                    base_sp = updates.get("system_prompt") or cur.get("system_prompt", "")
                    if append_sp not in base_sp:
                        updates["system_prompt"] = f"{base_sp}\n{append_sp}".strip()
                    changed_parts.append("已更新系统人设记忆")
                if updates:
                    storage.save_settings(updates)
                    if new_call and new_call != "主人":
                        for h in self.history:
                            h["content"] = h["content"].replace("主人", new_call)
                return "系统记忆已更新：" + ("，".join(changed_parts) if changed_parts else "无变更")

            if name in PC_TOOL_NAMES:
                settings = storage.load_settings()
                return await asyncio.to_thread(
                    execute_pc_tool,
                    name,
                    args,
                    settings.get("workspace_root", str(Path(__file__).resolve().parent.parent)),
                    settings.get("safety_mode", "auto"),
                )

            if self.mcp_bridge is not None and self.mcp_bridge.is_mcp_tool(name):
                return await self.mcp_bridge.call_tool(name, args)

            return f"未知工具：{name}"
        except Exception as exc:
            logger.exception("Tool %s failed", name)
            return f"工具 {name} 执行失败：{exc}"

    async def _run_ollama_loop(
        self,
        client: httpx.AsyncClient,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_steps: int,
        source: str,
        tool_trace: list[dict[str, Any]],
        sentence_cb: Optional[Callable[[str], Awaitable[Any]]] = None,
    ) -> str:
        final_reply = ""
        if not tools and sentence_cb is not None:
            payload: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "stream": True,
                "keep_alive": -1,
                "options": {
                    "temperature": 0.5,
                    "num_ctx": 16384,
                    "num_predict": 1024,
                },
            }
            full_buf = ""
            pending = ""
            in_think = False
            async with client.stream("POST", f"{self.base_url}/api/chat", json=payload) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    try:
                        chunk_obj = json.loads(line)
                    except Exception:
                        continue
                    delta = (chunk_obj.get("message") or {}).get("content") or ""
                    if delta:
                        full_buf += delta
                        pending += delta
                        if "<think>" in pending:
                            in_think = True
                        if in_think:
                            if "</think>" in pending:
                                pending = re.sub(r".*?</think>", "", pending, flags=re.DOTALL)
                                in_think = False
                            else:
                                continue
                        # Emit complete sentences as soon as punctuation arrives (skip incomplete [emo:...] tags)
                        while True:
                            m = re.search(r"[。！？!?；;\n]", pending)
                            if not m:
                                break
                            idx = m.end()
                            seg = pending[:idx]
                            pending = pending[idx:]
                            seg_clean = re.sub(r"\[emo:[^\]]*\]", "", seg)
                            seg_clean = re.sub(r"\[工具[^\]]*\]", "", seg_clean).strip()
                            if seg_clean:
                                await sentence_cb(seg_clean)
                    if chunk_obj.get("done"):
                        break

            if not in_think and pending.strip():
                tail_clean = re.sub(r"\[emo:[^\]]*\]", "", pending)
                tail_clean = re.sub(r"\[工具[^\]]*\]", "", tail_clean).strip()
                if tail_clean:
                    await sentence_cb(tail_clean)

            final_reply = re.sub(r"<think>.*?</think>", "", full_buf, flags=re.DOTALL)
            final_reply = re.sub(r"\s*\[工具[^\]]*\]", "", final_reply).strip()
            return final_reply

        for _step in range(max_steps):
            payload = {
                "model": model,
                "messages": messages,
                "stream": False,
                "keep_alive": -1,
                "options": {
                    "temperature": 0.5,
                    "num_ctx": 16384,
                    "num_predict": 1024,
                },
            }
            if tools:
                payload["tools"] = tools

            resp = await client.post(f"{self.base_url}/api/chat", json=payload)
            resp.raise_for_status()
            msg = resp.json().get("message", {})
            tool_calls = msg.get("tool_calls") or []

            if not tool_calls:
                final_reply = (msg.get("content") or "").strip()
                final_reply = re.sub(r"<think>.*?</think>", "", final_reply, flags=re.DOTALL)
                final_reply = re.sub(r"\s*\[工具[^\]]*\]", "", final_reply).strip()
                break

            messages.append(msg)
            for tc in tool_calls:
                fn = tc.get("function", {})
                tname = fn.get("name", "")
                raw_args = fn.get("arguments", {})
                if isinstance(raw_args, str):
                    try:
                        args = json.loads(raw_args)
                    except Exception:
                        args = {}
                else:
                    args = raw_args or {}

                t0 = time.monotonic()
                logger.info("Harness[local/%s] step=%d tool=%s args=%s", source, _step + 1, tname, args)
                result = await self._execute_tool(tname, args)
                dur_ms = int((time.monotonic() - t0) * 1000)
                ok = not result.startswith(("工具 ", "安全限制", "安全护栏", "当前处于只读模式", "未知"))
                storage.add_tool_log(source, tname, args, result, dur_ms, ok=ok)
                tool_trace.append(
                    {"tool": tname, "args": args, "result": result[:400], "duration_ms": dur_ms, "ok": ok}
                )
                messages.append({"role": "tool", "content": result})
        return final_reply

    async def _generate_8b_status_narration(
        self,
        local_model: str,
        user_text: str,
        stage: str,
        completed_tools: list[str],
        current_tool: str,
    ) -> str:
        """Use fast local 8B model to generate a short, natural spoken status update while DeepSeek works."""
        done_desc = "、".join(completed_tools[-4:]) if completed_tools else "暂无"
        cur_desc = current_tool or "正在深度分析任务"
        prompt = (
            "你是桌宠小唛。主人交给你一个需要几秒钟处理的复杂任务，后台大脑正在执行。"
            "请结合当前进度，用一句简短亲切的中文口语安抚主人并播报状态（控制在12到22个字，不要用任何Markdown符号或括号）。\n"
            f"主人需求：{user_text[:80]}\n"
            f"阶段：{stage}\n"
            f"已完成工具：{done_desc}\n"
            f"当前正在：{cur_desc}\n"
            "只输出这一句口语播报："
        )
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(
                    f"{self.base_url}/api/chat",
                    json={
                        "model": local_model,
                        "messages": [{"role": "user", "content": prompt}],
                        "stream": False,
                        "keep_alive": -1,
                        "options": {"temperature": 0.6, "num_ctx": 16384, "num_predict": 48},
                    },
                )
                resp.raise_for_status()
                text = (resp.json().get("message", {}).get("content") or "").strip()
                text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
                text = text.strip('"\'“” ')
                if text:
                    return text
        except Exception as exc:
            logger.debug("[8B Narrator] fallback due to: %s", exc)

        if stage == "start":
            return "好的主人，我这就开始帮你处理，稍等几秒哦。"
        if current_tool:
            return f"正在帮你执行{current_tool}，马上就好啦。"
        return "还在加紧处理中，主人再稍等一下哦。"

    async def _run_deepseek_loop(
        self,
        client: httpx.AsyncClient,
        api_key: str,
        base_url: str,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_steps: int,
        source: str,
        tool_trace: list[dict[str, Any]],
        progress_state: Optional[dict[str, Any]] = None,
    ) -> str:
        endpoint = f"{base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        # Strip Ollama-specific image fields for text OpenAI payload
        oai_messages: list[dict[str, Any]] = [
            {"role": m["role"], "content": m["content"]} for m in messages
        ]
        final_reply = ""
        for _step in range(max_steps):
            if progress_state is not None:
                progress_state["current_tool"] = "规划下一步操作" if _step > 0 else "分析你的需求"
            payload: dict[str, Any] = {
                "model": model,
                "messages": oai_messages,
                "temperature": 0.4,
                "max_tokens": 1024,
            }
            if tools:
                payload["tools"] = tools
                payload["tool_choice"] = "auto"

            resp = await client.post(endpoint, headers=headers, json=payload)
            resp.raise_for_status()
            choice = resp.json()["choices"][0]
            msg = choice.get("message", {})
            tool_calls = msg.get("tool_calls") or []

            if not tool_calls:
                final_reply = (msg.get("content") or "").strip()
                final_reply = re.sub(r"<think>.*?</think>", "", final_reply, flags=re.DOTALL)
                final_reply = re.sub(r"\s*\[工具[^\]]*\]", "", final_reply).strip()
                break

            oai_messages.append(
                {
                    "role": "assistant",
                    "content": msg.get("content") or "",
                    "tool_calls": tool_calls,
                }
            )
            for tc in tool_calls:
                tc_id = tc.get("id", f"call_{_step}")
                fn = tc.get("function", {})
                tname = fn.get("name", "")
                raw_args = fn.get("arguments", "{}")
                if isinstance(raw_args, str):
                    try:
                        args = json.loads(raw_args) if raw_args.strip() else {}
                    except Exception:
                        args = {}
                else:
                    args = raw_args or {}

                if progress_state is not None:
                    progress_state["current_tool"] = tname
                t0 = time.monotonic()
                logger.info("Harness[deepseek/%s] step=%d tool=%s args=%s", source, _step + 1, tname, args)
                result = await self._execute_tool(tname, args)
                dur_ms = int((time.monotonic() - t0) * 1000)
                ok = not result.startswith(("工具 ", "安全限制", "安全护栏", "当前处于只读模式", "未知"))
                storage.add_tool_log(source, tname, args, result, dur_ms, ok=ok)
                tool_trace.append(
                    {"tool": tname, "args": args, "result": result[:400], "duration_ms": dur_ms, "ok": ok}
                )
                if progress_state is not None:
                    progress_state["completed_tools"].append(tname)
                oai_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": result,
                    }
                )
        return final_reply

    async def _try_instant_command(
        self, user_text: str, source: str
    ) -> Optional[tuple[str, str, list[dict[str, Any]]]]:
        """Sub-millisecond fast-path for simple expression, time, volume, and app launch commands."""
        clean = re.sub(r"[\s，,。\.！!？?、~～]+", "", user_text)
        if not clean or len(clean) > 22:
            return None

        settings = storage.load_settings()
        user_call = str(settings.get("user_call_name") or "主人").strip()
        bot_name = str(settings.get("bot_name") or "小唛").strip()

        # 0. Instant pure wake-word / greeting reply (prevents 8B from confusing bot name & user name)
        wake_aliases = set(settings.get("wake_words") or []) | {"你好", "在吗", "在不在", "小唛在吗", "小麦在吗"}
        if clean in wake_aliases:
            return f"在呢，{user_call}！我是{bot_name}，有什么可以帮你的？", "happy", []

        # 1. Pure expression show-off commands (instant 0ms reply!)
        expr_rules = (
            (("生气", "炸毛", "发火", "凶一下"), "angry", "哼！气鼓鼓地瞪着你，怕了吧！"),
            (("开心", "笑一个", "笑一下", "乐一个"), "happy", "嘿嘿，今天也是超开心的小唛呀！"),
            (("坏笑", "得意", "邪魅"), "smirk", "哼哼，小菜一碟，本小唛聪明着呢！"),
            (("眨眼", "放电", "wink", "抛媚眼"), "wink", "哔咔，给你放个电，收到没呀！"),
            (("卖萌", "贴贴", "比心", "爱心", "亲亲"), "love", "贴贴主人，最喜欢你啦！"),
            (("白眼", "无语", "翻白眼"), "eyeroll", "切，无语子，翻个白眼给你看！"),
            (("委屈", "撒娇", "哭一个", "嘟嘴"), "pout", "呜呜，主人都不哄哄人家！"),
            (("惊讶", "震惊", "吃瓜", "吓一跳"), "surprised", "哇塞，真的假的呀！"),
            (("晕", "转圈", "眩晕"), "dizzy", "哎呀呀，转得我头都晕啦！"),
            (("睡觉", "打盹", "晚安", "困了"), "sleep", "呼呼，那我先眯一会儿啦，晚安！"),
        )
        if any(k in clean for k in ("给我看", "一下", "一个", "表情", "看看", "表演")) or len(clean) <= 5:
            for kws, emo, reply in expr_rules:
                if any(k in clean for k in kws):
                    logger.info("[FastPath] instant expression=%s for '%s'", emo, clean)
                    return reply, emo, []

        # 2. Instant current time / date query
        if any(k in clean for k in ("现在几点", "几点了", "几号", "星期几", "周几")) and "提醒" not in clean:
            now = datetime.now()
            weekdays = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
            reply = f"现在是{now.month}月{now.day}日{weekdays[now.weekday()]}，{now.hour}点{now.minute:02d}分。"
            logger.info("[FastPath] instant time query")
            return reply, "wink", [{"tool": "get_current_time(fast)", "args": {}, "result": reply, "duration_ms": 0, "ok": True}]

        # 2.5 Instant stop ESP32 music playback (must run before OS media keys & LLM)
        stop_music_kws = (
            "停止播放", "停止音乐", "停掉音乐", "别放了", "别唱了",
            "关掉音乐", "停止放歌", "停下音乐", "别放歌了",
        )
        if (
            any(k in clean for k in stop_music_kws)
            or clean in ("停", "停一下", "停止")
            or (
                self.music_player is not None
                and self.music_player.is_playing
                and any(k in clean for k in ("暂停播放", "暂停音乐", "闭嘴", "停下来"))
            )
        ):
            res = await self._execute_tool("stop_music", {})
            storage.add_tool_log(source, "stop_music", {}, res, 5, ok=True)
            logger.info("[FastPath] instant stop_music: %s", res)
            return f"好哒，{user_call}，音乐已经停掉啦！", "idle", [
                {"tool": "stop_music", "args": {}, "result": res, "duration_ms": 5, "ok": True}
            ]

        # 3. Instant media / volume controls
        vol_rules = (
            (("静音", "闭嘴别放", "关掉声音"), "mute", "好哒，已经帮你静音了！"),
            (("声音大", "音量大", "大声点", "调大音量", "大点声"), "up", "好哒，音量调大啦！"),
            (("声音小", "音量小", "小声点", "调小音量", "小点声"), "down", "好哒，音量调小啦！"),
            (("暂停播放", "继续播放", "暂停音乐", "播放音乐"), "play_pause", "已帮你切换播放状态！"),
            (("下一首", "切歌"), "next", "切到下一首啦！"),
            (("上一首",), "prev", "切回上一首啦！"),
        )
        for kws, act, reply in vol_rules:
            if any(k in clean for k in kws):
                res = await self._execute_tool("control_media_volume", {"action": act})
                storage.add_tool_log(source, "control_media_volume", {"action": act}, res, 5, ok=True)
                logger.info("[FastPath] instant volume action=%s", act)
                return reply, "wink", [{"tool": "control_media_volume", "args": {"action": act}, "result": res, "duration_ms": 5, "ok": True}]

        # 4. Instant app / website launch
        if clean.startswith(("打开", "帮我打开", "启动", "开一下")):
            app_map = {
                "b站": ("bilibili", "好哒，已经帮你打开B站啦！"),
                "哔哩哔哩": ("bilibili", "好哒，已经帮你打开B站啦！"),
                "记事本": ("notepad", "记事本已经打开啦！"),
                "计算器": ("calc", "计算器已经帮你打开啦！"),
                "资源管理器": ("explorer", "文件夹已经打开啦！"),
                "github": ("github", "已经帮你打开 GitHub 啦！"),
            }
            low = clean.lower()
            for kw, (target, reply) in app_map.items():
                if kw in low:
                    res = await self._execute_tool("open_app_or_url", {"target": target})
                    storage.add_tool_log(source, "open_app_or_url", {"target": target}, res, 5, ok=True)
                    logger.info("[FastPath] instant open target=%s", target)
                    return reply, "wink", [{"tool": "open_app_or_url", "args": {"target": target}, "result": res, "duration_ms": 5, "ok": True}]

        return None

    async def run(
        self,
        user_text: str,
        image_bytes: Optional[bytes] = None,
        image_b64: Optional[str] = None,
        source: str = "web",
        progress_cb: Optional[Callable[[str], Awaitable[Any]]] = None,
        sentence_cb: Optional[Callable[[str], Awaitable[Any]]] = None,
    ) -> tuple[str, str, list[dict[str, Any]]]:
        """Run dual-brain native Agent Harness loop:
        - Fast local 8B (Ollama, num_ctx=16384, num_predict=1024) for casual chat, vision, light tools & live progress narration
        - Cloud DeepSeek API for complex multi-step PC/coding/MCP tasks (with automatic local fallback)
        Returns (reply_text, emotion, tool_trace).
        """
        has_image = (image_bytes is not None) or bool(image_b64)
        if not has_image:
            instant = await self._try_instant_command(user_text, source)
            if instant is not None:
                reply, emo, trace = instant
                self.history.append({"role": "user", "content": user_text})
                self.history.append({"role": "assistant", "content": reply})
                if len(self.history) > MAX_HISTORY_TURNS * 2:
                    self.history = self.history[-(MAX_HISTORY_TURNS * 2) :]
                return reply, emo, trace

        settings = storage.load_settings()
        local_model = settings.get("ollama_model", "qwen3-vl:8b-instruct")
        base_prompt = settings.get("system_prompt", "")
        workspace_root = settings.get("workspace_root", str(Path(__file__).resolve().parent.parent))
        safety_mode = settings.get("safety_mode", "auto")
        max_steps = min(max(int(settings.get("max_agent_steps", 8)), 1), 12)

        brain, tool_group, route_reason = self._route_task(user_text, has_image, settings)
        tools = self._select_tools(tool_group)
        logger.info(
            "[Router] source=%s brain=%s tool_group=%s (%d tools) reason=%s",
            source, brain, tool_group, len(tools), route_reason,
        )

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        user_call = str(settings.get("user_call_name") or "主人").strip()
        bot_name = str(settings.get("bot_name") or "小唛").strip()
        identity_rule = (
            f"【身份与称呼】你的名字是「{bot_name}」（同音：小麦），用户的称呼是「{user_call}」。"
            + (f"请始终称呼用户为「{user_call}」，绝对不要叫“主人”。\n" if user_call != "主人" else "\n")
        )
        mem_ctx = memory_store.build_memory_context(user_text)
        emo_guide = (
            "【屏幕表情指令】你的2寸屏支持以下调皮表情：happy(开心)、smirk(得意坏笑/调侃)、wink(眨眼放电/爽快搞定)、"
            "love(贴贴喜欢)、surprised(吃瓜震惊)、eyeroll(无语白眼/吐槽)、pout(委屈道歉)、angry(傲娇炸毛)、"
            "dizzy(晕头转向/难倒了)、sleep(困倦晚安)、speaking(平静)。\n"
            "每次回复最开头必须输出一个最贴合当前语气的标签，格式严格为 [emo:表情名]（例如 [emo:smirk]小菜一碟，已经搞定啦！），"
            "请积极、多样地运用调皮表情，不要总是用 happy 或 speaking。\n"
        )
        if tool_group == "none":
            full_system = (
                f"{base_prompt}\n\n"
                f"{identity_rule}"
                f"当前本地时间：{now_str}。\n"
                f"{emo_guide}"
                "请用简短自然的中文口语回复（1到3句话，无Markdown符号），方便语音播报。\n"
            )
        else:
            full_system = (
                f"{base_prompt}\n\n"
                f"{identity_rule}"
                f"当前本地时间：{now_str}。\n"
                f"当前电脑工作区：{workspace_root}（安全模式：{safety_mode}）。\n"
                f"{emo_guide}"
                "你是一个类似 Codex / Antigravity 的本地桌面 AI 智能体与生活助手，可以直接操作这台 Windows 电脑并执行多步任务！\n"
                "工作准则：\n"
                "1. 遇到需要查文件、读代码、改文件、运行 PowerShell 命令、打开应用/网页、读写剪贴板、调音量、查电脑状态、查天气、设提醒、修改系统称呼/人设或控制蓝牙的任务时，必须直接调用工具，不要凭空猜测或推脱。\n"
                "2. 复杂任务可连续多步调用工具（先 list_dir / search_files / read_file 了解情况，再 write_file / edit_file / run_shell 执行与验证）。\n"
                "3. 当用户说“记住…”或透露个人偏好/信息时，必须调用 remember_fact 写入永久记忆；当用户说“不要叫我主人，叫我XX”时，必须调用 update_system_setting。\n"
                "4. 最终回复用简短自然的中文口语（1到3句话，无Markdown符号），方便语音播报。\n"
            )
        if mem_ctx:
            full_system += f"\n{mem_ctx}\n"

        user_msg: dict[str, Any] = {"role": "user", "content": user_text}
        if image_bytes is not None:
            user_msg["images"] = [base64.b64encode(image_bytes).decode("ascii")]
        elif image_b64:
            user_msg["images"] = [image_b64]

        messages: list[dict[str, Any]] = [{"role": "system", "content": full_system}]
        messages.extend(self.history[-(MAX_HISTORY_TURNS * 2) :])
        messages.append(user_msg)

        tool_trace: list[dict[str, Any]] = []
        final_reply = ""

        # Concurrent local-8B status narrator when running complex DeepSeek tasks
        done_event = asyncio.Event()
        progress_state: dict[str, Any] = {"completed_tools": [], "current_tool": ""}
        narrator_task: Optional[asyncio.Task] = None

        async def narrator_worker():
            # Wait 1.5s first: if DeepSeek finishes quickly, don't interrupt with unnecessary filler
            try:
                await asyncio.wait_for(done_event.wait(), timeout=1.5)
                return
            except asyncio.TimeoutError:
                pass

            # 1st narration: warm acknowledgment + what we're starting on
            if not done_event.is_set() and progress_cb is not None:
                text = await self._generate_8b_status_narration(
                    local_model,
                    user_text,
                    stage="刚开始处理",
                    completed_tools=progress_state["completed_tools"],
                    current_tool=progress_state["current_tool"],
                )
                if not done_event.is_set() and text:
                    await progress_cb(text)

            # Periodic follow-ups every 8s (up to 2 updates) for longer multi-step tasks
            for _ in range(2):
                try:
                    await asyncio.wait_for(done_event.wait(), timeout=8.0)
                    return
                except asyncio.TimeoutError:
                    pass
                if not done_event.is_set() and progress_cb is not None:
                    text = await self._generate_8b_status_narration(
                        local_model,
                        user_text,
                        stage="任务仍在执行中",
                        completed_tools=progress_state["completed_tools"],
                        current_tool=progress_state["current_tool"],
                    )
                    if not done_event.is_set() and text:
                        await progress_cb(text)

        if brain == "deepseek" and progress_cb is not None:
            narrator_task = asyncio.create_task(narrator_worker())

        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                if brain == "deepseek":
                    ds_key = str(settings.get("deepseek_api_key", "")).strip()
                    ds_base = str(settings.get("deepseek_base_url", "https://api.deepseek.com/v1")).strip()
                    ds_model = str(settings.get("deepseek_model", "deepseek-chat")).strip() or "deepseek-chat"
                    try:
                        final_reply = await self._run_deepseek_loop(
                            client,
                            ds_key,
                            ds_base,
                            ds_model,
                            messages,
                            tools,
                            max_steps,
                            source,
                            tool_trace,
                            progress_state=progress_state,
                        )
                    except Exception as exc:
                        logger.warning("DeepSeek API failed (%s); falling back to local Ollama %s", exc, local_model)
                        brain = "local(fallback)"
                        final_reply = await self._run_ollama_loop(
                            client, local_model, messages, tools, max_steps, source, tool_trace
                        )
                else:
                    final_reply = await self._run_ollama_loop(
                        client,
                        local_model,
                        messages,
                        tools,
                        max_steps,
                        source,
                        tool_trace,
                        sentence_cb=sentence_cb if not tools else None,
                    )
        finally:
            done_event.set()
            if narrator_task is not None:
                try:
                    await asyncio.wait_for(narrator_task, timeout=12.0)
                except Exception:
                    narrator_task.cancel()

        if not final_reply:
            final_reply = "好的，已经帮你处理好啦！"

        final_reply, emotion = extract_emotion_tag(final_reply)
        if not final_reply:
            final_reply = "好的，已经帮你处理好啦！"

        # Deterministic naming/system-setting guard: e.g. "不要叫我主人，叫我小明"
        called_names = {t["tool"] for t in tool_trace}
        if "update_system_setting" not in called_names:
            name_m = re.search(r"(?:不要叫我[^，,。]*[，,\s]*)?(?:以后|请)?(?:改)?叫我(?:叫我)?([^\s，,。！!？?]{1,8})", user_text)
            if name_m and not any(bad in user_text for bad in ("什么", "干嘛", "为什么")):
                new_call = name_m.group(1).strip()
                if new_call and new_call not in ("什么", "名字"):
                    res = await self._execute_tool("update_system_setting", {"user_call_name": new_call})
                    tool_trace.append({"tool": "update_system_setting(auto)", "args": {"user_call_name": new_call}, "result": res, "ok": True})

        # Deterministic reminder guard: if user asked to set a reminder and 8B didn't invoke add_reminder
        if "add_reminder" not in called_names and "提醒我" in user_text:
            if not any(q in user_text for q in ("干嘛", "什么", "有哪些", "多少", "吗", "？", "?")):
                due_at = None
                min_m = re.search(r"(\d+)\s*分钟[后以内]?", user_text)
                hr_m = re.search(r"(\d+)\s*小时[后以内]?", user_text)
                clk_m = re.search(r"(今天|明天|后天)?\s*(早上|上午|中午|下午|晚上)?\s*(\d{1,2})\s*[点:：]\s*(\d{1,2})?", user_text)
                if min_m:
                    due_at = time.time() + int(min_m.group(1)) * 60.0
                elif hr_m:
                    due_at = time.time() + int(hr_m.group(1)) * 3600.0
                elif clk_m:
                    day_kw, period_kw, h_str, m_str = clk_m.groups()
                    hour = int(h_str)
                    minute = int(m_str) if m_str else 0
                    if period_kw in ("下午", "晚上") and hour < 12:
                        hour += 12
                    now_dt = datetime.now()
                    target_dt = now_dt.replace(hour=min(hour, 23), minute=min(minute, 59), second=0, microsecond=0)
                    if day_kw == "明天":
                        target_dt = target_dt.fromtimestamp(target_dt.timestamp() + 86400)
                    elif day_kw == "后天":
                        target_dt = target_dt.fromtimestamp(target_dt.timestamp() + 172800)
                    elif target_dt.timestamp() <= time.time():
                        target_dt = target_dt.fromtimestamp(target_dt.timestamp() + 86400)
                    due_at = target_dt.timestamp()
                title_m = re.search(r"提醒我(.+)", user_text)
                rem_title = title_m.group(1).strip("。！!~ ") if title_m else user_text
                r = memory_store.add_reminder(rem_title, due_at=due_at)
                tool_trace.append({"tool": "add_reminder(auto)", "args": {"title": rem_title}, "result": f"saved #{r['id']}", "ok": True})

        # Deterministic memory guard: if user explicitly asks to remember something
        # and the 8B model answered verbally without invoking remember_fact, persist it automatically.
        if "remember_fact" not in called_names:
            m = re.search(r"(?:请|帮我|请你)?(?:永久)?记住[：:，,\s]*(.+)", user_text)
            if m and len(m.group(1).strip()) >= 2:
                fact = m.group(1).strip().rstrip("。！!~")
                item = memory_store.add_memory(fact, category="profile", importance=4)
                tool_trace.append({"tool": "remember_fact(auto)", "args": {"content": fact}, "result": f"saved #{item['id']}"})

        # Deterministic stop-music guard: if user asked to stop music or model claimed it stopped
        # without calling stop_music, stop the ESP32 music player directly.
        if (
            self.music_player is not None
            and "stop_music" not in called_names
            and (
                any(k in user_text for k in ("停止播放", "停止音乐", "停掉音乐", "别放了", "别唱了", "关掉音乐", "停止放歌"))
                or (
                    self.music_player.is_playing
                    and any(k in final_reply for k in ("已经停了", "已停止", "停掉啦", "音乐停了"))
                )
            )
        ):
            res = await self._execute_tool("stop_music", {})
            tool_trace.append({"tool": "stop_music(auto)", "args": {}, "result": res, "ok": True})
            logger.info("[AutoMusic] Deterministic stop_music: %s", res)

        # Deterministic music guard: if user named a song or assistant promised to play music
        # without invoking play_music, trigger real playback automatically so it never just "pretends".
        if (
            self.music_player is not None
            and "play_music" not in called_names
            and "stop_music" not in called_names
            and not self.music_player.has_pending()
        ):
            promised_play = any(
                k in final_reply
                for k in ("放给你听", "为你播放", "马上播放", "开始播放", "给你放", "这就放", "播放《")
            )
            if promised_play:
                song_m = re.search(r"《([^》]+)》", final_reply)
                song_query = song_m.group(1).strip() if song_m else user_text.strip("。！？!? ")
                if song_query:
                    try:
                        track = await self.music_player.prepare_track(song_query)
                        tool_trace.append({
                            "tool": "play_music(auto)",
                            "args": {"query": song_query},
                            "result": f"queued: {track['title']}",
                            "ok": True,
                        })
                        logger.info("[AutoMusic] Queued track: %s", track["title"])
                    except Exception as exc:
                        logger.warning("[AutoMusic] failed for %s: %s", song_query, exc)
                        # Be honest: never claim to be playing when no track could be resolved
                        final_reply = f"抱歉主人，我没能搜到《{song_query}》，网络音乐源暂时连不上，可以把歌放进 music 文件夹再试试。"
                        emotion = "pout"

        self.history.append({"role": "user", "content": user_text})
        self.history.append({"role": "assistant", "content": final_reply})
        if len(self.history) > MAX_HISTORY_TURNS * 2:
            self.history = self.history[-(MAX_HISTORY_TURNS * 2) :]

        # Fire-and-forget automatic background memory reflection & conflict consolidation
        asyncio.create_task(self.consolidate_memory_async(user_text, final_reply))
        return final_reply, emotion, tool_trace

    async def consolidate_memory_async(self, user_text: str, assistant_reply: str) -> None:
        """Background memory extractor: automatically remembers user facts/preferences
        and updates/overwrites conflicting existing memories without hurting Ollama KV cache.
        """
        text = user_text.strip()
        if len(text) < 4:
            return
        # Only invoke Ollama memory extractor when user speech likely contains personal facts/preferences,
        # preventing unnecessary Ollama queue contention and KV-cache eviction on casual chat!
        mem_signals = (
            "喜欢", "不喜欢", "讨厌", "爱喝", "爱吃", "不喝", "不吃", "改喝", "改吃",
            "记住", "别记", "忘掉", "我叫", "我是", "我在", "我的", "习惯",
            "上班", "工作", "职业", "住在", "生日", "过敏", "自媒体",
        )
        if not any(sig in text for sig in mem_signals):
            return
        try:
            existing = memory_store.list_memories(limit=40)
            mem_lines = (
                "\n".join(f"- id={m['id']} [{m['category']}] {m['content']}" for m in existing)
                if existing
                else "(暂无已有记忆)"
            )
            settings = storage.load_settings()
            user_call = str(settings.get("user_call_name") or "用户").strip()
            prompt = (
                "你是个人AI管家的【长期记忆整理器】。请分析用户刚刚说的一句话，判断是否包含值得长期记住的个人信息、偏好、习惯、工作或明确否定/改变（例如“我不喜欢冰美式”、“我改喝拿铁了”）。\n"
                "严格规则：\n"
                "1. 如果是普通闲聊、查天气、查电脑、问问题、打招呼、设提醒，没有透露用户自身长期信息，请直接返回空数组 []。\n"
                "2. **保持每条记忆原子化（一条只记一件事）**：绝对不要把不相关的新话题合并进已有记忆（例如不要把“叫我小明”拼接到“不喜欢喝冰美式”那条记忆后面）！\n"
                "3. 仅当新表达与【已有记忆】中的某一条属于**同一件事但发生冲突或需要修正**（例如旧记忆是喜欢冰美式，现在说不喜欢冰美式），才使用 update 修改该 id。\n"
                f"4. 记忆描述中用「{user_call}」或「用户」指代对方，不要使用“主人”。\n"
                "只输出纯 JSON 数组，不要输出任何解释或代码块，格式示例：\n"
                f'[{{"action":"add","category":"preference","content":"{user_call}不喜欢喝冰美式","importance":4}}]\n'
                f'或 [{{"action":"update","id":1,"category":"preference","content":"{user_call}不喜欢喝冰美式","importance":4}}]\n'
                "或 []\n\n"
                f"【已有记忆】\n{mem_lines}\n\n"
                f"【用户刚说的话】\n{text}\n"
            )
            model = settings.get("ollama_model", "qwen3-vl:8b-instruct")
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    f"{self.base_url}/api/chat",
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": prompt}],
                        "stream": False,
                        "keep_alive": -1,
                        "options": {"temperature": 0.1, "num_ctx": 16384, "num_predict": 220},
                    },
                )
                resp.raise_for_status()
                raw = (resp.json().get("message", {}).get("content") or "").strip()

            match = re.search(r"\[.*\]", raw, flags=re.DOTALL)
            if not match:
                return
            actions = json.loads(match.group(0))
            if not isinstance(actions, list):
                return

            for act in actions[:3]:
                if not isinstance(act, dict):
                    continue
                kind = str(act.get("action", "")).lower()
                if kind == "add" and act.get("content"):
                    item = memory_store.add_memory(
                        content=str(act["content"]),
                        category=str(act.get("category", "preference")),
                        importance=int(act.get("importance", 4)),
                    )
                    logger.info("[AutoMemory] Added #%s: %s", item["id"], item["content"])
                elif kind == "update" and act.get("id") is not None and act.get("content"):
                    ok = memory_store.update_memory(
                        memory_id=int(act["id"]),
                        content=str(act["content"]),
                        category=act.get("category"),
                        importance=act.get("importance"),
                    )
                    logger.info("[AutoMemory] Updated #%s (ok=%s): %s", act["id"], ok, act["content"])
                elif kind == "delete" and act.get("id") is not None:
                    memory_store.delete_memory(int(act["id"]))
                    logger.info("[AutoMemory] Deleted #%s", act["id"])
        except Exception as exc:
            logger.debug("[AutoMemory] skipped: %s", exc)
