# 出门远程使用（手机热点 + Cloudflare Tunnel）

## 工作方式
- 在家：ESP32 连家里 Wi-Fi，直连电脑 `ws://192.168.1.100:8000/ws/esp32`。
- 出门：家里 Wi-Fi 搜不到时，自动连手机 2.4GHz 热点，通过 `wss://<你的域名>/ws/esp32?token=...` 走 Cloudflare Tunnel 连回家里电脑。
- 安全：经隧道进来的请求只允许带正确 token 的 `/ws/esp32`，网页控制台和所有 REST 接口（含能执行 shell 的）一律返回 403，只能在局域网使用。

## 一次性准备（需要你本人操作，涉及 Cloudflare 账号登录）
前提：有一个托管在 Cloudflare 的域名。

```powershell
cd <你的项目目录>\esp32-local-ai-robot\tools
.\cloudflared.exe tunnel login                       # 浏览器里登录并选择域名
.\cloudflared.exe tunnel create xiaomai
.\cloudflared.exe tunnel route dns xiaomai xiaomai.你的域名
```

然后创建 `C:\Users\<你的用户名>\.cloudflared\config.yml`：

```yaml
tunnel: xiaomai
credentials-file: C:\Users\<你的用户名>\.cloudflared\<隧道ID>.json
ingress:
  - hostname: xiaomai.你的域名
    service: http://127.0.0.1:8000
  - service: http_status:404
```

运行隧道（可改为开机自启服务：`cloudflared.exe service install`）：

```powershell
.\cloudflared.exe tunnel run xiaomai
```

## 固件配置
编辑 `firmware/include/board_config.h`：
- `WIFI_SSID_HOTSPOT` / `WIFI_PASSWORD_HOTSPOT`：手机热点名称和密码（必须是 2.4GHz）
- `REMOTE_HOST`：`xiaomai.你的域名`
- `REMOTE_TOKEN`：填入首次启动服务端后 `server/data/settings.json` 中自动生成的 `remote_token`

然后用 TTL(CH340) 口烧录。

## 不想买域名时（临时测试）
```powershell
.\cloudflared.exe tunnel --url http://127.0.0.1:8000
```
会得到一个随机 `https://xxxx.trycloudflare.com` 地址，但每次重启都会变，需要重新改固件，仅用于验证。

## 注意
- 服务端必须用新版代码重启后才有隧道防护，**启动隧道前务必确认已重启**。
- 固件当前用 TLS 加密但不校验证书（`beginSSL` 不带指纹），可防被动窃听，防不了主动中间人。
- token 等同密码，不要泄露、不要提交到代码仓库。
