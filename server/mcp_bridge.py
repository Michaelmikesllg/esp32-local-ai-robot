import json
import logging
import sys
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from storage import DATA_DIR

logger = logging.getLogger("mcp-bridge")

MCP_CONFIG_FILE = DATA_DIR / "mcp_servers.json"

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    MCP_AVAILABLE = True
except Exception as exc:
    logger.warning("MCP SDK unavailable: %s", exc)
    ClientSession = None
    StdioServerParameters = None
    stdio_client = None
    MCP_AVAILABLE = False


def default_mcp_config() -> dict[str, Any]:
    demo_script = str(Path(__file__).resolve().parent / "mcp_demo_server.py")
    return {
        "servers": {
            "local_life": {
                "enabled": True,
                "transport": "stdio",
                "command": sys.executable,
                "args": [demo_script],
                "env": {},
                "description": "内置示例 MCP Server（电脑状态 / 灵感笔记 / 计算器）",
            }
        }
    }


def load_mcp_config() -> dict[str, Any]:
    if not MCP_CONFIG_FILE.exists():
        cfg = default_mcp_config()
        MCP_CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        return cfg
    try:
        return json.loads(MCP_CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return default_mcp_config()


def save_mcp_config(cfg: dict[str, Any]) -> dict[str, Any]:
    MCP_CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg


class MCPBridge:
    def __init__(self) -> None:
        self._stack = AsyncExitStack()
        self.sessions: dict[str, Any] = {}
        self.tool_registry: dict[str, tuple[str, str, dict[str, Any]]] = {}
        self.server_errors: dict[str, str] = {}

    async def start(self) -> None:
        await self.close()
        self._stack = AsyncExitStack()
        self.sessions.clear()
        self.tool_registry.clear()
        self.server_errors.clear()

        if not MCP_AVAILABLE:
            self.server_errors["sdk"] = "mcp Python SDK 未安装"
            return

        cfg = load_mcp_config()
        servers = cfg.get("servers", {})
        for name, scfg in servers.items():
            if not scfg.get("enabled", True):
                continue
            transport = scfg.get("transport", "stdio")
            try:
                if transport == "stdio":
                    params = StdioServerParameters(
                        command=scfg["command"],
                        args=scfg.get("args", []),
                        env=scfg.get("env") or None,
                    )
                    read_stream, write_stream = await self._stack.enter_async_context(
                        stdio_client(params)
                    )
                    session = await self._stack.enter_async_context(
                        ClientSession(read_stream, write_stream)
                    )
                    await session.initialize()
                    tools_resp = await session.list_tools()
                    self.sessions[name] = session
                    for t in tools_resp.tools:
                        full_name = f"mcp__{name}__{t.name}"
                        params_schema = (
                            getattr(t, "input_schema", None)
                            or getattr(t, "inputSchema", None)
                            or {"type": "object", "properties": {}}
                        )
                        schema = {
                            "type": "function",
                            "function": {
                                "name": full_name,
                                "description": f"[MCP:{name}] {t.description or t.name}",
                                "parameters": params_schema,
                            },
                        }
                        self.tool_registry[full_name] = (name, t.name, schema)
                    logger.info("MCP server '%s' connected with %d tools", name, len(tools_resp.tools))
                else:
                    self.server_errors[name] = f"暂不支持的传输类型: {transport}"
            except Exception as exc:
                logger.exception("Failed to start MCP server '%s'", name)
                self.server_errors[name] = str(exc)

    async def close(self) -> None:
        try:
            await self._stack.aclose()
        except Exception:
            pass
        self.sessions.clear()
        self.tool_registry.clear()

    def get_ollama_tools(self) -> list[dict[str, Any]]:
        return [entry[2] for entry in self.tool_registry.values()]

    def is_mcp_tool(self, full_name: str) -> bool:
        return full_name in self.tool_registry

    async def call_tool(self, full_name: str, arguments: dict[str, Any]) -> str:
        if full_name not in self.tool_registry:
            return f"未找到 MCP 工具：{full_name}"
        server_name, tool_name, _ = self.tool_registry[full_name]
        session = self.sessions.get(server_name)
        if session is None:
            return f"MCP 服务 {server_name} 未连接"
        result = await session.call_tool(tool_name, arguments or {})
        parts = []
        for item in getattr(result, "content", []) or []:
            text = getattr(item, "text", None)
            if text is not None:
                parts.append(text)
            else:
                parts.append(str(item))
        return "\n".join(parts) if parts else "执行成功"

    def status(self) -> dict[str, Any]:
        return {
            "sdk_available": MCP_AVAILABLE,
            "connected_servers": list(self.sessions.keys()),
            "errors": self.server_errors,
            "tools": [
                {
                    "name": k,
                    "server": v[0],
                    "tool": v[1],
                    "description": v[2]["function"]["description"],
                }
                for k, v in self.tool_registry.items()
            ],
        }
