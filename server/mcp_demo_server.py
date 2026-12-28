import ast
import operator
import subprocess
from datetime import datetime
from pathlib import Path
import psutil
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("local-life-tools")
NOTES_DIR = Path(__file__).resolve().parent / "data" / "notes"
NOTES_DIR.mkdir(parents=True, exist_ok=True)


@mcp.tool()
def get_pc_status() -> str:
    """获取主人桌面电脑的实时 CPU、内存、磁盘和 NVIDIA 显卡状态。"""
    cpu = psutil.cpu_percent(interval=0.2)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("C:\\")
    gpu_info = ""
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,temperature.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=3,
        ).strip()
        if out:
            parts = [p.strip() for p in out.split(",")]
            if len(parts) >= 4:
                gpu_info = f"；显卡 {parts[0]} 温度 {parts[1]}°C，显存 {parts[2]}/{parts[3]} MB"
    except Exception:
        pass
    return (
        f"CPU 使用率 {cpu:.0f}%，内存已用 {mem.percent:.0f}%（{mem.used/1024**3:.1f}/{mem.total/1024**3:.1f} GB），"
        f"C 盘剩余 {disk.free/1024**3:.1f} GB{gpu_info}"
    )


@mcp.tool()
def save_quick_note(title: str, content: str) -> str:
    """帮主人把灵感、备忘或自媒体选题保存为本地 Markdown 笔记。"""
    safe_title = "".join(c for c in title if c.isalnum() or c in (" ", "-", "_", "，", "。")).strip() or "note"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = NOTES_DIR / f"{ts}_{safe_title[:24]}.md"
    path.write_text(f"# {title}\n\n- 记录时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n{content}\n", encoding="utf-8")
    return f"已保存笔记到 {path.name}"


_ALLOWED_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
    ast.USub: operator.neg,
}


def _safe_eval(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_OPS:
        return _ALLOWED_OPS[type(node.op)](_safe_eval(node.left), _safe_eval(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_OPS:
        return _ALLOWED_OPS[type(node.op)](_safe_eval(node.operand))
    raise ValueError("不支持的表达式")


@mcp.tool()
def calculate_math(expression: str) -> str:
    """精准计算四则运算或日常算账表达式，例如 '(128 + 56) * 3'。"""
    tree = ast.parse(expression.strip(), mode="eval")
    val = _safe_eval(tree.body)
    return f"{expression} = {val}"


if __name__ == "__main__":
    mcp.run()
