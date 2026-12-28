# 硬件引脚对照与组装说明（S3-CAM-DevPro V2.0）

本文档基于 **GOOUUU ESP32-S3-CAM (N16R8)** + **S3-CAM-DevPro V2.0 扩展板** + **2.0 寸 ST7789 IPS 彩屏** 原理图实测核对整理，所有引脚与 `firmware/include/board_config.h` 保持 100% 一致。

## 1. 扩展板机械尺寸参考

![CAM 智能扩展板尺寸图](images/expansion_board_dimensions.png)

- 扩展板主体外框：`64.5 mm × 37.6 mm`
- 双排母标准间距：`25.4 mm`（适配标准 GOOUUU ESP32-S3-CAM 排针）

---

## 2. 完整 GPIO 引脚映射表

### 2.0 寸 IPS 彩屏（ST7789 · `240×320`）
> **重要提醒**：`GPIO19` 与 `GPIO20` 在 ESP32-S3 内部复用了原生 USB `OTG`（左口），请始终使用右侧 `TTL`（CH340）口进行烧录与串口调试。

| 屏幕信号 | 宏定义 | ESP32-S3 GPIO |
| :--- | :--- | :---: |
| SPI 时钟 SCLK | `LCD_PIN_SCLK` | **19** |
| SPI 数据 MOSI | `LCD_PIN_MOSI` | **20** |
| 复位 RST | `LCD_PIN_RST` | **21** |
| 数据/命令 DC | `LCD_PIN_DC` | **47** |
| 片选 CS | `LCD_PIN_CS` | **45** |
| 背光控制 BL | `LCD_PIN_BL` | **38** |

### 音频模块（扩展板板载集成）

| 模块 | 信号 | 宏定义 | ESP32-S3 GPIO |
| :--- | :--- | :--- | :---: |
| **INMP441 数字麦克风** | I2S WS (LRCLK) | `I2S_MIC_WS` | **1** |
| | I2S SCK (BCLK) | `I2S_MIC_SCK` | **2** |
| | I2S SD (DOUT) | `I2S_MIC_SD` | **42** |
| **MAX98357A I2S 功放** | I2S DOUT (DIN) | `I2S_SPK_DOUT` | **39** |
| | I2S BCLK | `I2S_SPK_BCLK` | **40** |
| | I2S LRC | `I2S_SPK_LRC` | **41** |

### 按键与电池管理

| 功能 | 宏定义 | ESP32-S3 GPIO | 说明 |
| :--- | :--- | :---: | :--- |
| 按键 1（唤醒/打断/配网） | `PIN_PTT_BUTTON` | **0** | 低电平有效 |
| 按键 2（一键拍照识图） | `PIN_CAM_BUTTON` | **46** | 低电平有效 |
| 锂电池电压检测 | `PIN_BAT_ADC` | **14** | 分压 ADC 采样 |
| 充电状态检测 | `PIN_CHGR_STAT` | **3** | TP4054 充电芯片状态脚 |

### OV2640 板载摄像头

| 信号 | GPIO | 信号 | GPIO |
| :--- | :---: | :--- | :---: |
| `XCLK` | 15 | `Y9` / `Y8` / `Y7` | 16 / 17 / 18 |
| `SIOD` (SDA) | 4 | `Y6` / `Y5` / `Y4` | 12 / 10 / 8 |
| `SIOC` (SCL) | 5 | `Y3` / `Y2` | 9 / 11 |
| `VSYNC` / `HREF` / `PCLK` | 6 / 7 / 13 | `PWDN` / `RESET` | -1 / -1 |
