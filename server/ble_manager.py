import logging
from typing import Any

logger = logging.getLogger("ble-manager")

try:
    from bleak import BleakClient, BleakScanner
    BLEAK_AVAILABLE = True
except Exception:
    BleakClient = None
    BleakScanner = None
    BLEAK_AVAILABLE = False


class BLEManager:
    def __init__(self) -> None:
        self.clients: dict[str, Any] = {}
        self.device_info: dict[str, dict[str, Any]] = {}

    def status(self) -> dict[str, Any]:
        connected = []
        for addr, client in list(self.clients.items()):
            is_conn = bool(getattr(client, "is_connected", False))
            if not is_conn:
                self.clients.pop(addr, None)
                self.device_info.pop(addr, None)
                continue
            info = self.device_info.get(addr, {})
            connected.append(
                {
                    "address": addr,
                    "name": info.get("name", addr),
                    "writable_chars": info.get("writable_chars", []),
                }
            )
        return {"available": BLEAK_AVAILABLE, "connected": connected}

    async def scan(self, timeout: float = 5.0) -> list[dict[str, Any]]:
        if not BLEAK_AVAILABLE:
            raise RuntimeError("bleak 未安装，请先运行 pip install bleak")
        discovered = await BleakScanner.discover(timeout=timeout, return_adv=True)
        results = []
        for addr, (dev, adv) in discovered.items():
            name = dev.name or adv.local_name or "(未命名设备)"
            rssi = getattr(adv, "rssi", None)
            results.append(
                {
                    "address": addr,
                    "name": name,
                    "rssi": rssi,
                    "connected": addr in self.clients and bool(self.clients[addr].is_connected),
                }
            )
        results.sort(key=lambda x: x["rssi"] if x["rssi"] is not None else -999, reverse=True)
        return results

    async def connect(self, address: str, name: str = "") -> dict[str, Any]:
        if not BLEAK_AVAILABLE:
            raise RuntimeError("bleak 未安装")
        if address in self.clients and self.clients[address].is_connected:
            return self.device_info[address]

        client = BleakClient(address, timeout=12.0)
        await client.connect()
        writable_chars = []
        for svc in client.services:
            for char in svc.characteristics:
                props = set(char.properties)
                if "write" in props or "write-without-response" in props:
                    writable_chars.append(
                        {
                            "uuid": char.uuid,
                            "service": svc.uuid,
                            "description": char.description or "",
                            "properties": sorted(props),
                        }
                    )
        self.clients[address] = client
        self.device_info[address] = {
            "address": address,
            "name": name or address,
            "writable_chars": writable_chars,
        }
        logger.info("BLE connected: %s (%d writable chars)", address, len(writable_chars))
        return self.device_info[address]

    async def disconnect(self, address: str) -> None:
        client = self.clients.pop(address, None)
        self.device_info.pop(address, None)
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass

    async def write(
        self,
        address: str,
        char_uuid: str,
        payload: str,
        mode: str = "text",
    ) -> dict[str, Any]:
        client = self.clients.get(address)
        if client is None or not client.is_connected:
            raise RuntimeError(f"设备 {address} 未连接，请先连接")
        if mode == "hex":
            cleaned = payload.replace(" ", "").replace("0x", "").replace(",", "")
            raw = bytes.fromhex(cleaned)
        else:
            raw = payload.encode("utf-8")
        await client.write_gatt_char(char_uuid, raw)
        logger.info("BLE write to %s [%s]: %s (%d bytes)", address, char_uuid, payload, len(raw))
        return {"ok": True, "bytes_sent": len(raw)}
