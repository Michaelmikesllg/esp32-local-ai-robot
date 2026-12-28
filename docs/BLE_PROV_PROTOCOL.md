# 小唛（XiaoMai）BLE 蓝牙配网协议说明

供手机 App（Flutter / 微信小程序 / Web Bluetooth / nRF Connect）直接连接小唛进行 Wi-Fi 与远程服务器配置。

## 1. 如何让小唛进入蓝牙配网模式
以下任意一种方式都会进入配网模式（屏幕显示眨眼 `BLE Setup...`，广播蓝牙名 `XiaoMai-Setup`）：
1. **自动进入**：开机扫描不到任何已保存的 Wi-Fi（或全部连接失败）时自动进入。
2. **开机长按**：按住机身 `BUTTON1`（GPIO 0）约 1.2 秒以上开机。
3. **随时三击**：正常运行期间，连续快速短按 `BUTTON1` **3 次**（1.2 秒内），小唛会自动重启并进入蓝牙配网模式。

*(配网成功后，Wi-Fi 信息会永久保存进 NVS 闪存，并自动关闭蓝牙以节省内存和保证音频/Wi-Fi 稳定性。)*

---

## 2. BLE GATT 服务与特征值

- **蓝牙设备名**：`XiaoMai-Setup`
- **Service UUID**：`4fafc201-1fb5-459e-8fcc-c5c9c331914b`

| 特征值 | UUID | 权限 | 说明 |
| :--- | :--- | :--- | :--- |
| **WIFI_SCAN** | `beb5483e-36e1-4688-b7f5-ea07361b26a8` | `READ` | 读取周围 2.4GHz Wi-Fi 列表（JSON 数组） |
| **CONFIG_WRITE** | `beb5483e-36e1-4688-b7f5-ea07361b26a9` | `WRITE` | 写入目标 Wi-Fi 与可选远程地址（JSON） |
| **STATUS** | `beb5483e-36e1-4688-b7f5-ea07361b26aa` | `READ \| NOTIFY` | 实时接收配网连接状态（JSON） |

---

## 3. 数据格式示例

### 3.1 读取附近 Wi-Fi（`WIFI_SCAN`）
```json
[
  {"s": "YOUR_2.4G_WIFI_SSID", "r": -42},
  {"s": "Cafe_2.4G", "r": -61}
]
```
- `s`：Wi-Fi 名称（SSID）
- `r`：信号强度（RSSI）

### 3.2 下发配网信息（写入 `CONFIG_WRITE`）
```json
{
  "ssid": "Cafe_2.4G",
  "pass": "12345678",
  "remote": true,
  "host": "可选，新Tunnel域名",
  "token": "可选，新remote_token"
}
```
- `ssid`、`pass`：必填。
- `remote`：可选。`true` 表示走远程 `wss://` 隧道，`false` 表示连家里局域网 `ws://`。如果不传，默认只要不是家里路由器名称就自动设为 `true`。
- `host`、`token`：可选。不传则沿用上次保存或固件内置的地址。

### 3.3 状态通知（订阅 `STATUS`）
1. 就绪：`{"state":"ready","mac":"aa:bb:cc:dd:ee:ff"}`
2. 连接中：`{"state":"connecting","ssid":"Cafe_2.4G"}`
3. 成功（随后自动退出蓝牙开始连 AI 服务）：`{"state":"connected","ip":"192.168.1.88"}`
4. 失败（停留在蓝牙模式，可直接重新下发）：`{"state":"failed","reason":"wifi_connect_failed"}`
