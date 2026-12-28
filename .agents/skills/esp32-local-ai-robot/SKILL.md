---
name: esp32-local-ai-robot
description: >-
  End-to-end automated bring-up, firmware flashing, troubleshooting, and local AI server
  deployment skill for the 97-RMB GOOUUU ESP32-S3-CAM (N16R8) + S3-CAM-DevPro V2.0 +
  2.0" ST7789 IPS desktop AI companion robot ("XiaoMai / 小唛"). Use when configuring
  Wi-Fi/LAN IP, building or flashing ESP32-S3 firmware with PlatformIO, debugging COM
  port or GPIO conflicts, or installing and running the local Ollama + Whisper + TTS server.
---

# ESP32-S3 本地 AI 桌面机器人（小唛）智能体部署 Skill

本 Skill 用于指导 AI 编程智能体（如 Antigravity）在用户**无需手写一行代码**的情况下，全自动完成 97 元 ESP32-S3 桌面 AI 机器人的固件配置、编译烧录、故障自愈与电脑端本地 AI 服务部署。

---

## 1. 硬件黄金准则与避坑（动手前必查）

- **标准硬件组合**：
  - 核心板：`GOOUUU ESP32-S3-CAM (N16R8)`（16MB Flash / 8MB OPI PSRAM，板载 OV2640 摄像头）
  - 扩展板：`S3-CAM-DevPro V2.0`（板载 INMP441 I2S 数字麦克风 + MAX98357A I2S 功放 + 白色 JST 喇叭/电池座）
  - 屏幕：`2.0" ST7789 IPS (240×320)` 8-Pin 直插彩屏
- **第一大坑（双 Type-C 口引脚复用）**：
  - 2.0 寸彩屏虽接在排插上，但在 ESP32-S3 芯片内部，`LCD_PIN_SCLK = GPIO19` 与 `LCD_PIN_MOSI = GPIO20` **复用了左侧原生 USB `OTG` 口的数据脚**。
  - **强制规则**：指导用户始终将数据线插在**右侧 `TTL`（CH340 独立串口芯片）Type-C 口**进行编译烧录与串口监控；绝不要在已插屏状态下用左侧 `OTG` 口烧录。
- **Wi-Fi 频段限制**：
  - ESP32-S3 仅支持 **2.4GHz Wi-Fi**，提醒用户填写 2.4G SSID，切勿填写纯 5GHz 频段名称。
- **已验证 100% 正确的引脚定义（切勿随意修改）**：
  - 屏幕 ST7789：`SCLK=19, MOSI=20, RST=21, DC=47, CS=45, BL=38`
  - I2S 麦克风 INMP441：`WS=1, SCK=2, SD=42`
  - I2S 功放 MAX98357A：`DOUT=39, BCLK=40, LRC=41`
  - OV2640 摄像头：`XCLK=15, SIOD=4, SIOC=5, Y9=16, Y8=17, Y7=18, Y6=12, Y5=10, Y4=8, Y3=9, Y2=11, VSYNC=6, HREF=7, PCLK=13`
  - 按键与电源：`BUTTON1(PTT)=0, BUTTON2(CAM)=46, BAT_ADC=14, CHGR_STAT=3`

---

## 2. 标准自动执行流程

当用户要求“帮我配置并烧录小唛”或“帮我把这个机器人跑起来”时，按以下 4 步顺序执行：

### Step 1：收集本机环境与网络信息
1. 自动探测本机局域网 IPv4 地址（Windows：`ipconfig` 或 Python `socket`；macOS/Linux：`ifconfig` / `ip addr`），选取 `192.168.x.x` / `10.x.x.x` 局域网地址。
2. 自动探测连接的 CH340 串口号（Windows：`Get-CimInstance Win32_SerialPort` 或 `pio device list`）。若未发现串口，提示用户确认插在右侧 `TTL` 口、使用数据线而非纯充电线，并检查 CH340 驱动。
3. 向用户确认 **2.4GHz Wi-Fi SSID 与密码**（不要硬编码或提交到公开 Git 仓库！）。

### Step 2：更新固件配置并编译烧录
1. 编辑 `firmware/include/board_config.h` 中的 `WIFI_SSID`、`WIFI_PASSWORD` 与 `SERVER_HOST`（电脑局域网 IP），保留其余所有已核对引脚不动。
2. 在 `firmware/` 目录下运行 PlatformIO 编译与烧录：
   ```bash
   pio run -t upload --upload-port <COMx>
   ```
3. **自动排错闭环**：
   - 若编译报缺库/头文件错误：优先检查 `firmware/platformio.ini` 中的 `lib_deps` 与 `build_flags` 并自动修复重试。
   - 若烧录报 `Failed to connect to ESP32-S3`：提示用户确认插的是右侧 `TTL` 口，或按住 `BOOT` → 短按 `RST` → 松开 `BOOT` 进入下载模式后立即重烧。
4. 烧录成功后打开串口检查输出（`115200` 波特率，抓 5–10 秒日志退出，不要死挂），确认看到 Wi-Fi 连接成功与屏幕初始化正常。

### Step 3：部署并启动本地电脑端 AI 服务
1. 检查本地是否已安装 **Ollama** 以及目标视觉模型（默认 `qwen3-vl:8b-instruct`，见 `server/config.py`；若用户显存不足 8GB，建议改用更轻量的视觉模型并同步更新 `OLLAMA_MODEL`）。
2. 在 `server/` 下创建隔离虚拟环境 `.venv`，安装 `requirements.txt`，并运行 `python download_models.py` 下载离线语音识别与中文语音合成模型。
3. 确认 Windows 防火墙允许局域网访问本机 TCP `8000` 端口。
4. 启动 `python main.py`，验证 `http://127.0.0.1:8000` 返回 HTTP 200，且 ESP32 成功通过 WebSocket `/ws/esp32` 连上服务端。

### Step 4：端到端验收测试清单
引导用户按顺序实测 4 项功能，全部通过即完成交付：
1. **开机表情**：2.0 寸彩屏正常亮起待机表情，无花屏或白屏。
2. **语音唤醒对话**：说「你好小唛」，小喇叭清晰回复且屏幕表情随倾听/思考/说话实时切换。
3. **视觉识图**：拿任意物体对准摄像头说「看看这是什么」，确认抓拍并准确描述物体。
4. **控电脑与记忆**：尝试说「放一首歌」或「记住我明天早上九点开会」，确认工具调用与记忆写入正常。

---

## 3. 安全红线
- 修改 `firmware/include/board_config.h` 写入用户真实 Wi-Fi 密码或远程 Token 后，**切勿**将其 `git commit` 或推送到公开仓库；保持 `board_config.example.h` 为脱敏模板。
- 若用户需要自定义新表情，可直接修改 `firmware/include/face_ui.h` 中的矢量几何绘制函数，无需引入占空间的大位图。
