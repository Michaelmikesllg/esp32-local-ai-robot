import os
import re
import subprocess
import webbrowser
from pathlib import Path
from typing import Any

DEFAULT_WORKSPACE = str(Path(__file__).resolve().parent.parent)

# Hard-blocked dangerous shell patterns even in auto mode
DANGEROUS_SHELL_PATTERNS = (
    r"\bformat-volume\b",
    r"\bformat\.com\b",
    r"\bformat\s+[a-z]:",
    r"\bremove-item\b.*-recurse.*-force.*c:\\windows",
    r"\brm\s+-rf\s+/",
    r"\bshutdown\b",
    r"\brestart-computer\b",
    r"\breg\s+delete\b",
    r"\bdiskpart\b",
    r"\bbcdedit\b",
)

PC_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "列出指定目录下的文件和子文件夹（相对路径默认基于当前工作区）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "目录路径，留空表示工作区根目录"}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取本地文本或代码文件的内容（支持按起止行号分页读取）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件路径（相对工作区或绝对路径）"},
                    "start_line": {"type": "integer", "description": "起始行号（从1开始，可选）"},
                    "end_line": {"type": "integer", "description": "结束行号（可选，默认最多读120行）"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "在当前工作区内创建新文件或覆写已有文件。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "工作区内的文件路径"},
                    "content": {"type": "string", "description": "要写入的完整文本内容"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "精准修改工作区内的文本/代码文件，将 target 原文替换为 replacement。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "工作区内的文件路径"},
                    "target": {"type": "string", "description": "文件中要替换的精确原文本"},
                    "replacement": {"type": "string", "description": "替换后的新文本"},
                },
                "required": ["path", "target", "replacement"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "在当前工作区中按文件名或文本关键词搜索文件。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "要搜索的关键词或文件名片段"},
                    "search_content": {"type": "boolean", "description": "是否同时搜索文件内容，默认 true"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": "在当前工作区执行 Windows PowerShell 命令（用于运行脚本、查 git 状态、测试代码、查询本机信息等）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "要执行的 PowerShell 命令"},
                    "timeout_sec": {"type": "integer", "description": "超时秒数（默认 20，最大 60）"},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_app_or_url",
            "description": "在本机电脑上打开指定网页 URL、文件夹或常用桌面应用（如 notepad、calc、explorer、vscode、bilibili、github）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "网址、文件路径或应用名"}
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "clipboard_tool",
            "description": "读取或写入 Windows 系统剪贴板文本。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "read 或 write"},
                    "text": {"type": "string", "description": "当 action=write 时要写入剪贴板的文本"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "control_media_volume",
            "description": "控制当前 Windows 电脑的系统音量或媒体播放（mute/up/down/play_pause/next/prev）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "mute, up, down, play_pause, next, prev"},
                    "steps": {"type": "integer", "description": "当 action 为 up/down 时调节步数（默认 5）"},
                },
                "required": ["action"],
            },
        },
    },
]

PC_TOOL_NAMES = {t["function"]["name"] for t in PC_TOOL_SCHEMAS}
WRITE_TOOLS = {"write_file", "edit_file", "run_shell"}


def _resolve_path(raw_path: str, workspace_root: str, must_inside_workspace: bool = False) -> Path:
    root = Path(workspace_root or DEFAULT_WORKSPACE).resolve()
    p = Path(raw_path) if raw_path else root
    if not p.is_absolute():
        p = (root / p).resolve()
    else:
        p = p.resolve()
    if must_inside_workspace:
        try:
            p.relative_to(root)
        except ValueError:
            raise PermissionError(f"安全限制：写入路径必须在工作区 {root} 内（当前路径：{p}）")
    return p


def _truncate(text: str, max_chars: int = 2600) -> str:
    if len(text) <= max_chars:
        return text
    half = max_chars // 2
    return text[:half] + f"\n... [已截断 {len(text) - max_chars} 字符] ...\n" + text[-half:]


def execute_pc_tool(
    name: str,
    args: dict[str, Any],
    workspace_root: str = DEFAULT_WORKSPACE,
    safety_mode: str = "auto",
) -> str:
    if safety_mode == "readonly" and name in WRITE_TOOLS:
        return f"当前处于只读模式（readonly），已拦截写/执行操作：{name}。请在控制台切换为 safe 或 auto 模式。"

    if name == "list_dir":
        target = _resolve_path(str(args.get("path", "")), workspace_root, must_inside_workspace=False)
        if not target.exists() or not target.is_dir():
            return f"目录不存在：{target}"
        items = []
        for entry in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:60]:
            kind = "[DIR]" if entry.is_dir() else f"{entry.stat().st_size} B"
            items.append(f"{entry.name:36s} {kind}")
        return f"目录 {target} ({len(items)} 项):\n" + ("\n".join(items) if items else "(空目录)")

    if name == "read_file":
        target = _resolve_path(str(args.get("path", "")), workspace_root, must_inside_workspace=False)
        if not target.exists() or not target.is_file():
            return f"文件不存在：{target}"
        start_line = max(1, int(args.get("start_line") or 1))
        end_line = int(args.get("end_line") or (start_line + 119))
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        sliced = lines[start_line - 1 : end_line]
        numbered = [f"{i}: {line}" for i, line in enumerate(sliced, start=start_line)]
        header = f"文件 {target} (共 {len(lines)} 行，显示 {start_line}-{min(end_line, len(lines))} 行):\n"
        return _truncate(header + "\n".join(numbered))

    if name == "write_file":
        target = _resolve_path(str(args.get("path", "")), workspace_root, must_inside_workspace=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        content = str(args.get("content", ""))
        target.write_text(content, encoding="utf-8")
        return f"已写入文件 {target}（{len(content)} 字符）"

    if name == "edit_file":
        target = _resolve_path(str(args.get("path", "")), workspace_root, must_inside_workspace=True)
        if not target.exists():
            return f"文件不存在：{target}"
        old = target.read_text(encoding="utf-8")
        needle = str(args.get("target", ""))
        repl = str(args.get("replacement", ""))
        if not needle or needle not in old:
            return f"未在 {target} 中找到目标文本，未做修改。"
        count = old.count(needle)
        target.write_text(old.replace(needle, repl), encoding="utf-8")
        return f"已更新 {target}（共替换 {count} 处）"

    if name == "search_files":
        root = _resolve_path("", workspace_root, must_inside_workspace=False)
        query = str(args.get("query", "")).strip().lower()
        search_content = bool(args.get("search_content", True))
        if not query:
            return "请提供搜索关键词。"
        name_hits = []
        content_hits = []
        skip_dirs = {".git", ".pio", "__pycache__", "node_modules", "models"}
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in skip_dirs]
            for fn in filenames:
                fp = Path(dirpath) / fn
                rel = str(fp.relative_to(root))
                if query in fn.lower():
                    name_hits.append(rel)
                if search_content and len(content_hits) < 20 and fp.suffix.lower() in {
                    ".py", ".cpp", ".h", ".c", ".md", ".txt", ".json", ".html", ".js", ".ini", ".yaml", ".yml"
                }:
                    try:
                        if fp.stat().st_size <= 300_000:
                            for idx, line in enumerate(fp.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                                if query in line.lower():
                                    content_hits.append(f"{rel}:{idx}: {line.strip()[:120]}")
                                    break
                    except Exception:
                        pass
        out = []
        if name_hits:
            out.append("文件名匹配:\n" + "\n".join(name_hits[:15]))
        if content_hits:
            out.append("内容匹配:\n" + "\n".join(content_hits[:15]))
        return "\n\n".join(out) if out else f"在 {root} 中未找到与 '{query}' 匹配的结果。"

    if name == "run_shell":
        cmd = str(args.get("command", "")).strip()
        if not cmd:
            return "命令不能为空。"
        low = cmd.lower()
        for pat in DANGEROUS_SHELL_PATTERNS:
            if re.search(pat, low):
                return f"安全护栏已拦截高危命令：{cmd}"
        timeout = min(max(int(args.get("timeout_sec") or 20), 3), 60)
        cwd = str(_resolve_path("", workspace_root, must_inside_workspace=False))
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        combined = (res.stdout or "") + ("\n[STDERR]\n" + res.stderr if res.stderr else "")
        return _truncate(f"退出码: {res.returncode}\n{combined.strip() or '(无输出)'}")

    if name == "open_app_or_url":
        target = str(args.get("target", "")).strip()
        shortcuts = {
            "notepad": "notepad.exe",
            "记事本": "notepad.exe",
            "calc": "calc.exe",
            "计算器": "calc.exe",
            "explorer": "explorer.exe",
            "资源管理器": "explorer.exe",
            "vscode": "code",
            "bilibili": "https://www.bilibili.com",
            "b站": "https://www.bilibili.com",
            "github": "https://github.com",
            "baidu": "https://www.baidu.com",
        }
        mapped = shortcuts.get(target.lower(), target)
        if mapped.startswith(("http://", "https://")):
            webbrowser.open(mapped)
            return f"已在浏览器打开：{mapped}"
        os.startfile(mapped)
        return f"已在本机打开：{mapped}"

    if name == "clipboard_tool":
        action = str(args.get("action", "read")).lower()
        if action == "write":
            text = str(args.get("text", ""))
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $input"],
                input=text,
                text=True,
                check=True,
                timeout=5,
            )
            return f"已写入系统剪贴板（{len(text)} 字符）。"
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return _truncate(f"当前剪贴板内容：\n{res.stdout.strip() or '(空)'}")

    if name == "control_media_volume":
        action = str(args.get("action", "")).lower()
        steps = min(max(int(args.get("steps") or 5), 1), 25)
        vk_map = {
            "mute": 0xAD,
            "down": 0xAE,
            "up": 0xAF,
            "next": 0xB0,
            "prev": 0xB1,
            "play_pause": 0xB3,
        }
        if action not in vk_map:
            return f"不支持的媒体控制动作：{action}"
        vk = vk_map[action]
        repeat = steps if action in ("up", "down") else 1
        ps = (
            "Add-Type -TypeDefinition 'using System.Runtime.InteropServices; "
            "public class K { [DllImport(\"user32.dll\")] public static extern void keybd_event(byte v, byte s, uint f, int e); }'; "
            f"1..{repeat} | ForEach-Object {{ [K]::keybd_event({vk},0,0,0); [K]::keybd_event({vk},0,2,0); Start-Sleep -Milliseconds 30 }}"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, timeout=6)
        return f"已执行系统媒体/音量控制：{action}"

    return f"未知本机工具：{name}"
