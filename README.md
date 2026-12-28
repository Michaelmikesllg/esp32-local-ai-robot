# 🤖 小唛 · 97 元手搓 ESP32-S3 本地 AI 桌面机器人

> **不到 100 元硬件成本 · 全程本地运行 0 云端月费 · 支持 Antigravity 智能体一键烧录与部署（0 行手写代码）**

![ESP32 桌面 AI 机器人封面](docs/images/cover_preview.png)

本项目是一套完整的 **ESP32-S3-CAM 桌面 AI 陪聊机器人（小唛）** 开源工程，包含：
- **ESP32-S3 端固件（`firmware/`）**：语音采集/播放、摄像头按需拍照、2.0 寸 ST7789 彩屏 14 种极简几何动态表情、Wi-Fi + WebSocket 实时通信与蓝牙配网。
- **本地电脑端 AI 大脑（`server/`）**：FastAPI + WebSocket 服务端、本地多模态大模型（Ollama `qwen3-vl:8b-instruct`）、离线语音识别（Faster-Whisper / SenseVoice）、离线中文语音合成（Sherpa-ONNX MeloTTS）、本地记忆小本本（SQLite）、语音控制电脑工具（点播音乐、打开软件/网页）。
- **配套 Antigravity 智能体 Skill（`.agents/skills/esp32-local-ai-robot/SKILL.md`）**：把本仓库直接拖进 Antigravity，告诉智能体你的 Wi-Fi 信息和串口号，即可自动完成改配置、编译、烧录、报错自修复与服务端启动。

---

## 1. 整体架构：小板子当感官，自家电脑当大脑

![总体架构图](docs/images/architecture_overview.png)

| 端侧 | 核心职责 | 关键技术 |
| :--- | :--- | :--- |
| **桌面端 · ESP32-S3（¥97）** | 听声音、看东西、开口说、切表情 | `ESP32-S3 N16R8` + `OV2640` + `INMP441` 麦克风 + `MAX98357A` 功放 + `ST7789 2.0"` 彩屏 |
| **局域网直连** | 实时双向语音流 / 图片帧 / 表情指令 | 家里 2.4GHz Wi-Fi + WebSocket（全本地，0 云端订阅费） |
| **电脑端 · 本地智能体大脑** | 语音识别、大模型思考、视觉识图、记忆、控制电脑 | `FastAPI` + `Ollama` + `Faster-Whisper` + `Sherpa-ONNX` + `SQLite` |

### 核心玩法
- **语音唤醒自然陪聊**：直接喊「你好小唛」，免按键连续对话。
- **按需视觉识图**：平时只传音频省资源；一旦说「看看、这是什么」，ESP32 自动抓拍发给本地多模态大模型识别。
- **语音控制电脑**：动动嘴就能让电脑播放《晴天》、打开常用软件或网页。
- **本地记忆小本本**：记住你的个人偏好与待办提醒，存在自己电脑里，下次聊起自动记得。
- **14 种代码绘制动态表情**：待机、倾听、思考、说话、大笑、坏笑、眨眼、心动、震惊、委屈、生气、打盹等，随对话状态实时切换。

---

## 2. 97 元硬件清单（BOM）与免焊组装

![97元零件全家福](docs/images/hardware_bom_97rmb.png)

网上可直接搜索对应套件（单买成本更低）：

| 序号 | 零件名称 | 规格型号 | 说明 |
| :---: | :--- | :--- | :--- |
| 1 | **ESP32 核心板** | GOOUUU ESP32-S3-CAM (`N16R8`, 16MB Flash / 8MB PSRAM) | 自带 OV2640 摄像头与双 Type-C 口 |
| 2 | **配套扩展板** | S3-CAM-DevPro V2.0 | 集成数字麦克风（INMP441）、功放（MAX98357A）与免焊排母 |
| 3 | **2.0 寸小彩屏** | ST7789 IPS `240×320` 8-Pin 直插屏 | 直接插在扩展板正面排母 |
| 4 | **腔体小扬声器** | 8Ω / 2W 腔体喇叭（带白色 JST 插头） | 插入扩展板背面 `SPK` 白色接口 |
| 5 | **锂电池** | 3.7V 锂电池（带保护板与白色 JST 插头） | 插入扩展板背面 `BAT` 白色接口 |

### 免焊直插 3 步组装
1. 将 **ESP32 核心板** 的黄色双排针对准 **扩展板** 背面黑色排母直接按紧。
2. 扣入 **OV2640 摄像头** 排线；将 **2.0 寸彩屏** 对准扩展板正面 8-Pin 排母插紧。
3. 把 **小喇叭** 和 **锂电池** 的红黑线分别插进扩展板背面对应的白色 JST 接口，拨动电源开关即可通电。

### 关键避坑：烧录一定要插右侧 `TTL` 口！

![双 Type-C 接口说明](docs/images/dual_usbc_ttl_tip.png)

> **为什么左边 `OTG` 口别用来烧录？**  
> 2.0 寸彩屏虽然插在排插上，但在 ESP32-S3 芯片内部，彩屏的 `SCLK / MOSI`（`GPIO19 / GPIO20`）与左侧 `OTG` Type-C 口的原生 USB 数据脚复用同一组引脚。  
> 连电脑烧录与看串口日志时，**请始终插在右侧 `TTL`（CH340 独立串口芯片）Type-C 口**，与屏幕引脚完全隔离，最稳不会冲突。

详细引脚表与扩展板尺寸请查看：[docs/PINOUT_AND_WIRING.md](docs/PINOUT_AND_WIRING.md)。

---

## 3. 快速上手（两种方式）

### 方式 A：配合 Antigravity 智能体全自动部署（推荐 · 0 行手写代码）

本仓库已内置专属 Skill：[`.agents/skills/esp32-local-ai-robot/SKILL.md`](.agents/skills/esp32-local-ai-robot/SKILL.md)。

1. 用 **Antigravity** 打开本仓库根目录。
2. 用数据线将开发板**右侧 `TTL` Type-C 口**连接到电脑（首次使用请先安装 CH340 串口驱动）。
3. 直接对 Antigravity 说：
   > “请按照仓库里的 `esp32-local-ai-robot` skill，帮我配置好 2.4G Wi-Fi（名称 `xxx`，密码 `xxx`）和本机局域网 IP，编译烧录 ESP32 固件，并帮我安装依赖、启动本地 AI 服务端。”
4. 智能体会自动读取引脚与配置规范、改写 `board_config.h`、调用 PlatformIO 编译烧录（遇到报错自动修复重烧），并拉起本地语音服务。

### 方式 B：手动编译烧录与启动

#### 第 1 步：配置并烧录 ESP32-S3 固件
1. 编辑 `firmware/include/board_config.h`（参考 `board_config.example.h`），填入你的 **2.4GHz Wi-Fi 名称/密码** 和 **电脑局域网 IP**（Windows 下执行 `ipconfig` 查看 IPv4 地址）：
   ```cpp
   #define WIFI_SSID        "YOUR_2.4G_WIFI_SSID"
   #define WIFI_PASSWORD    "YOUR_WIFI_PASSWORD"
   #define SERVER_HOST      "192.168.1.100"
   #define SERVER_PORT      8000
   ```
2. 电脑安装 [PlatformIO](https://platformio.org/)（VS Code 插件或 `pip install platformio`），数据线插到开发板**右侧 `TTL` 口**后执行：
   ```bash
   cd firmware
   pio run -t upload
   pio device monitor -b 115200
   ```

#### 第 2 步：启动本地电脑端 AI 服务
1. 安装 [Ollama](https://ollama.com/) 并拉取本地视觉大模型（建议显存 ≥ 8GB；低显存可换成 `qwen2.5vl:3b` 等轻量模型并在 `server/config.py` 中修改 `OLLAMA_MODEL`）：
   ```bash
   ollama pull qwen3-vl:8b-instruct
   ```
2. 创建 Python 环境、安装依赖并下载本地离线语音模型：
   ```bash
   cd server
   python -m venv .venv
   # Windows PowerShell 激活虚拟环境：
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   python download_models.py
   ```
3. 启动服务（或直接双击根目录 `启动小唛服务.bat`）：
   ```bash
   python main.py
   ```
4. 浏览器打开 `http://127.0.0.1:8000` 可直接查看连接状态、测试语音/识图/表情，以及管理记忆与工具。

> **安全提示**：本地服务端内置了语音控制电脑与 PowerShell 执行工具（`server/pc_tools.py`），虽已对 Cloudflare Tunnel 公网入口做了 403 拦截，但局域网默认端口 `8000` 无登录鉴权。**请仅在受信任的家庭局域网内运行，切勿直接将 `8000` 端口映射到公网。**

---

## 4. 目录结构

```text
esp32-local-ai-robot/
├── .agents/skills/esp32-local-ai-robot/
│   └── SKILL.md                  # 配套 Antigravity 智能体技能（自动配置/烧录/排错）
├── firmware/
│   ├── platformio.ini            # PlatformIO 编译与 PSRAM/分区配置
│   ├── include/
│   │   ├── board_config.example.h # 硬件引脚与 Wi-Fi 配置模板（已脱敏）
│   │   ├── board_config.h        # 固件配置（填入你自己的 Wi-Fi 与 IP 后烧录）
│   │   ├── face_ui.h             # 14 种代码绘制极简几何动态表情引擎
│   │   └── ble_prov.h            # 蓝牙配网协议实现
│   └── src/
│       └── main.cpp              # ESP32-S3 音频/摄像头/屏幕/WebSocket 主程序
├── server/
│   ├── main.py                   # FastAPI + WebSocket 主服务与网页控制台
│   ├── agent_engine.py           # 本地智能体调度（对话/识图/工具调用/记忆）
│   ├── asr_engine.py             # 离线语音识别引擎
│   ├── tts_engine.py             # 离线中文语音合成引擎
│   ├── llm_engine.py             # 本地 Ollama 大模型适配层
│   ├── memory_store.py           # 本地 SQLite 记忆小本本
│   ├── pc_tools.py               # 语音控制电脑（打开软件/网页/播放控制）
│   ├── music_player.py           # 本地/在线音乐点播模块
│   ├── download_models.py        # 离线语音模型一键下载脚本
│   ├── config.py                 # 唤醒词、识图触发词与大模型参数配置
│   └── requirements.txt          # Python 依赖清单
├── docs/
│   ├── PINOUT_AND_WIRING.md      # 完整原理图引脚表与组装细节
│   ├── BLE_PROV_PROTOCOL.md      # 蓝牙配网协议文档
│   ├── REMOTE_ACCESS.md          # 出门手机热点 + Cloudflare 远程连接指南
│   └── images/                   # 架构图、零件图、接口特写与扩展板尺寸图
├── start_server.ps1              # PowerShell 启动脚本
├── 启动小唛服务.bat              # Windows 一键双击启动脚本
└── README.md
```

---

## 5. 常见问题排查

- **烧录一直连不上串口 / 提示 Failed to connect**：
  1. 确认数据线插在**右侧 `TTL` 口**，而不是左侧 `OTG` 口。
  2. 确认数据线支持数据传输（部分纯充电线无数据芯），且已安装 CH340 驱动。
  3. 必要时按住 `BOOT` 键不放 → 短按一下 `RST` 键 → 松开 `BOOT` 键再烧录。
- **ESP32 连不上家里 Wi-Fi**：
  - ESP32-S3 **仅支持 2.4GHz Wi-Fi**，请确认路由器开启了 2.4G 频段（或填写 2.4G SSID）。
- **板子已连上 Wi-Fi 但连不上电脑服务端**：
  - 确认电脑与 ESP32 在同一局域网、Windows 防火墙已放行 TCP `8000` 端口，且 `board_config.h` 中的 `SERVER_HOST` 与电脑当前 IPv4 一致。

---

## 6. 下一期升级路线

- **Episode 4**：使用 **Antigravity 自动化 3D 建模 + 3D 打印**，为「小唛」定制并打印一件萌萌的桌面专属外壳，彻底告别裸板！

欢迎点个 Star ⭐ 关注后续更新！
