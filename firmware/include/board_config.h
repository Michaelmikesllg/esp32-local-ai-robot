#pragma once

// ============================================================
// 1. Wi-Fi & 桌面电脑服务端地址配置（烧录前请修改为你的实际信息）
// ============================================================
#define WIFI_SSID        "YOUR_2.4G_WIFI_SSID"      // ESP32-S3 仅支持 2.4GHz，优先匹配 2.4G 名称
#define WIFI_SSID_ALT    "YOUR_BACKUP_WIFI_SSID"   // 若路由器为双频合一则自动回退到此名称
#define WIFI_PASSWORD    "YOUR_WIFI_PASSWORD"
#define SERVER_HOST      "192.168.1.100"   // 你的桌面电脑局域网 IP
#define SERVER_PORT      8000
#define SERVER_WS_PATH   "/ws/esp32"

// ---- 出门远程模式（手机热点 + Cloudflare Tunnel）----
// 手机 2.4GHz 个人热点（留空则不启用远程模式）
#define WIFI_SSID_HOTSPOT      ""
#define WIFI_PASSWORD_HOTSPOT  ""
// Cloudflare Tunnel 域名（不带 https://，例如 xiaomai.example.com；留空则不启用）
#define REMOTE_HOST      ""
#define REMOTE_PORT      443
// 与服务端 settings.json 中 remote_token 一致，服务端会校验
#define REMOTE_TOKEN     ""

// ============================================================
// 2. 功能开关（已按 ESP32S3-CAM-KZB-V2_0.pdf 原理图 100% 核对）
// ============================================================
#define ENABLE_CAMERA    1
#define ENABLE_AUDIO     1
#define ENABLE_DISPLAY   1

// ============================================================
// 3. 按键与电源检测引脚（S3-CAM-DevPro V2.0 原理图已核对）
// ============================================================
#define PIN_PTT_BUTTON   0   // BUTTON1: 唤醒/打断/配网按键（按住说话，低电平有效）
#define PIN_CAM_BUTTON   46  // BUTTON2: 预留按键（短按一键拍照识图，低电平有效）
#define PIN_BAT_ADC      14  // 锂电池电压分压检测 ADC
#define PIN_CHGR_STAT    3   // TP4054 充电状态引脚

// ============================================================
// 4. GOOUUU ESP32-S3-CAM V1.5 板载摄像头引脚（原理图已核对）
// ============================================================
#define CAM_PIN_PWDN     -1
#define CAM_PIN_RESET    -1
#define CAM_PIN_XCLK     15
#define CAM_PIN_SIOD     4
#define CAM_PIN_SIOC     5
#define CAM_PIN_Y9       16
#define CAM_PIN_Y8       17
#define CAM_PIN_Y7       18
#define CAM_PIN_Y6       12
#define CAM_PIN_Y5       10
#define CAM_PIN_Y4       8
#define CAM_PIN_Y3       9
#define CAM_PIN_Y2       11
#define CAM_PIN_VSYNC    6
#define CAM_PIN_HREF     7
#define CAM_PIN_PCLK     13

// ============================================================
// 5. S3-CAM-DevPro V2.0 音频引脚（原理图已核对）
//    - 麦克风: INMP441 (LR 接地 = 左声道)
//    - 功放: MAX98357A (SD_MODE# 通过 1M 电阻上拉常开)
// ============================================================
#define AUDIO_SAMPLE_RATE 16000

#define I2S_MIC_WS       1
#define I2S_MIC_SCK      2
#define I2S_MIC_SD       42

#define I2S_SPK_DOUT     39
#define I2S_SPK_BCLK     40
#define I2S_SPK_LRC      41

// ============================================================
// 6. 2.0 寸 IPS 彩屏引脚（ST7789 240x320，原理图已核对）
//    注意：GPIO19/20 复用原生 USB OTG，烧录调试请始终使用 TTL(CH340) 口
// ============================================================
#define LCD_WIDTH        240
#define LCD_HEIGHT       320
#define LCD_PIN_SCLK     19
#define LCD_PIN_MOSI     20
#define LCD_PIN_RST      21
#define LCD_PIN_DC       47
#define LCD_PIN_CS       45
#define LCD_PIN_BL       38
