#pragma once
#include <LovyanGFX.hpp>
#include "board_config.h"

class LGFX_ST7789 : public lgfx::LGFX_Device {
    lgfx::Panel_ST7789 _panel;
    lgfx::Bus_SPI _bus;
    lgfx::Light_PWM _light;

public:
    LGFX_ST7789() {
        {
            auto cfg = _bus.config();
            cfg.spi_host = SPI2_HOST;
            cfg.spi_mode = 0;
            cfg.freq_write = 40000000;
            cfg.freq_read = 16000000;
            cfg.spi_3wire = true;
            cfg.use_lock = true;
            cfg.dma_channel = SPI_DMA_CH_AUTO;
            cfg.pin_sclk = LCD_PIN_SCLK;
            cfg.pin_mosi = LCD_PIN_MOSI;
            cfg.pin_miso = -1;
            cfg.pin_dc = LCD_PIN_DC;
            _bus.config(cfg);
            _panel.setBus(&_bus);
        }
        {
            auto cfg = _panel.config();
            cfg.pin_cs = LCD_PIN_CS;
            cfg.pin_rst = LCD_PIN_RST;
            cfg.pin_busy = -1;
            cfg.panel_width = LCD_WIDTH;
            cfg.panel_height = LCD_HEIGHT;
            cfg.offset_x = 0;
            cfg.offset_y = 0;
            cfg.offset_rotation = 0;
            cfg.invert = true;
            cfg.rgb_order = false;
            cfg.bus_shared = false;
            _panel.config(cfg);
        }
        {
            auto cfg = _light.config();
            cfg.pin_bl = LCD_PIN_BL;
            cfg.invert = false;
            cfg.freq = 44100;
            cfg.pwm_channel = 7;
            _light.config(cfg);
            _panel.setLight(&_light);
        }
        setPanel(&_panel);
    }
};

// 14 playful, expressive emotions for Style-A (Monochrome Minimalist Geometric)
enum class FaceEmotion {
    IDLE,       // 偷瞄待机
    HAPPY,      // 眯眼大笑
    SMIRK,      // 得意坏笑
    WINK,       // 眨眼放电
    LOVE,       // 贴贴心动
    LISTENING,  // 认真倾听
    THINKING,   // 鬼点子思考
    SPEAKING,   // 开心说话
    SURPRISED,  // 吃瓜震惊
    EYEROLL,    // 无语白眼
    POUT,       // 委屈巴巴
    ANGRY,      // 炸毛生气
    DIZZY,      // 晕头转向
    SLEEP       // 打盹睡觉
};

// Style-A: Monochrome Minimalist Geometric (Pure Black + Crisp White + Minimal Amber Accent)
class CuteFaceUI {
    LGFX_ST7789 _tft;
    LGFX_Sprite _canvas;
    FaceEmotion _emotion = FaceEmotion::IDLE;

    // Strictly minimal color palette
    uint16_t _colBg = 0;
    uint16_t _colMain = 0;     // Crisp pure white (#F5F5F7)
    uint16_t _colDim = 0;      // Soft dim white (#6E737D) for sleep/secondary
    uint16_t _colAccent = 0;   // Subtle warm amber (#F59E0B) used sparingly for thinking/dizzy

    // Smoothly interpolated eye geometry (left & right)
    float _lw = 62, _lh = 78, _rw = 62, _rh = 78;
    float _tlw = 62, _tlh = 78, _trw = 62, _trh = 78;
    float _lookX = 0, _lookY = 0, _tLookX = 0, _tLookY = 0;
    float _blinkOpen = 1.0f;

    unsigned long _lastFrameMs = 0;
    unsigned long _nextBlinkMs = 0;
    unsigned long _nextGlanceMs = 0;
    int _blinkStage = 0;  // 0=open, 1=closing, 2=opening
    int _tick = 0;

    void drawEyeBlock(int cx, int cy, int w, int h, int r, uint16_t col) {
        if (h < 6) h = 6;
        if (w < 6) w = 6;
        if (r > h / 2) r = h / 2;
        if (r > w / 2) r = w / 2;
        _canvas.fillRoundRect(cx - w / 2, cy - h / 2, w, h, r, col);
    }

    void drawThickLine(int x0, int y0, int x1, int y1, int thickness, uint16_t col) {
        int half = thickness / 2;
        for (int dy = -half; dy <= half; dy++) {
            for (int dx = -half; dx <= half; dx++) {
                if (dx * dx + dy * dy <= half * half + 1) {
                    _canvas.drawLine(x0 + dx, y0 + dy, x1 + dx, y1 + dy, col);
                }
            }
        }
    }

    void drawHeartEye(int cx, int cy, int r, uint16_t col) {
        _canvas.fillCircle(cx - r / 2, cy - r / 3, r / 2 + 1, col);
        _canvas.fillCircle(cx + r / 2, cy - r / 3, r / 2 + 1, col);
        _canvas.fillTriangle(cx - r, cy - r / 6, cx + r, cy - r / 6, cx, cy + r, col);
    }

    void updateTargets() {
        switch (_emotion) {
            case FaceEmotion::IDLE:
                _tlw = 60; _tlh = 76; _trw = 60; _trh = 76;
                break;
            case FaceEmotion::HAPPY:
                _tlw = 68; _tlh = 66; _trw = 68; _trh = 66;
                _tLookX = 0; _tLookY = -4;
                break;
            case FaceEmotion::SMIRK:
                // Playful asymmetric mischievous eyes
                _tlw = 64; _tlh = 54; _trw = 66; _trh = 72;
                _tLookX = 6; _tLookY = -2;
                break;
            case FaceEmotion::WINK:
                _tlw = 62; _tlh = 78; _trw = 62; _trh = 20;
                _tLookX = -2; _tLookY = -2;
                break;
            case FaceEmotion::LOVE:
                _tlw = 64; _tlh = 64; _trw = 64; _trh = 64;
                _tLookX = 0; _tLookY = 0;
                break;
            case FaceEmotion::LISTENING:
                _tlw = 68; _tlh = 88; _trw = 68; _trh = 88;
                _tLookX = 0; _tLookY = -8;
                break;
            case FaceEmotion::THINKING:
                // Curious asymmetric sizes
                _tlw = 64; _tlh = 74; _trw = 50; _trh = 46;
                break;
            case FaceEmotion::SPEAKING:
                _tlw = 62; _tlh = 72; _trw = 62; _trh = 72;
                _tLookX = 0; _tLookY = -4;
                break;
            case FaceEmotion::SURPRISED:
                _tlw = 74; _tlh = 88; _trw = 74; _trh = 88;
                _tLookX = 0; _tLookY = -6;
                break;
            case FaceEmotion::EYEROLL:
                _tlw = 66; _tlh = 62; _trw = 66; _trh = 62;
                _tLookX = 4; _tLookY = -4;
                break;
            case FaceEmotion::POUT:
                _tlw = 62; _tlh = 66; _trw = 62; _trh = 66;
                _tLookX = 0; _tLookY = 4;
                break;
            case FaceEmotion::ANGRY:
                _tlw = 66; _tlh = 68; _trw = 66; _trh = 68;
                _tLookX = 0; _tLookY = -2;
                break;
            case FaceEmotion::DIZZY:
                _tlw = 60; _tlh = 60; _trw = 60; _trh = 60;
                _tLookX = 0; _tLookY = 0;
                break;
            case FaceEmotion::SLEEP:
                _tlw = 64; _tlh = 10; _trw = 64; _trh = 10;
                _tLookX = 0; _tLookY = 10;
                break;
        }
    }

public:
    CuteFaceUI() : _canvas(&_tft) {}

    void init() {
        _tft.init();
        _tft.setRotation(0);  // 240x320 portrait matching S3-CAM-DevPro V2.0
        _tft.setBrightness(230);
        _canvas.setPsram(true);
        _canvas.setColorDepth(16);
        _canvas.createSprite(LCD_WIDTH, LCD_HEIGHT);

        _colBg = _canvas.color565(0, 0, 0);
        _colMain = _canvas.color565(245, 245, 247);  // Crisp Apple-style pure white
        _colDim = _canvas.color565(120, 126, 136);   // Muted grey-white for sleep/secondary
        _colAccent = _canvas.color565(245, 158, 11); // Minimal warm amber accent

        _nextBlinkMs = millis() + 2000;
        _nextGlanceMs = millis() + 3000;
        updateTargets();
        render();
    }

    void setEmotion(FaceEmotion emo, const char* label = nullptr) {
        (void)label;
        _emotion = emo;
        _blinkStage = 0;
        _blinkOpen = 1.0f;
        updateTargets();
        render();
    }

    void setEmotionByName(const char* name, const char* label = nullptr) {
        if (!name) { setEmotion(FaceEmotion::IDLE, label); return; }
        if (strcmp(name, "happy") == 0) setEmotion(FaceEmotion::HAPPY, label);
        else if (strcmp(name, "smirk") == 0) setEmotion(FaceEmotion::SMIRK, label);
        else if (strcmp(name, "wink") == 0) setEmotion(FaceEmotion::WINK, label);
        else if (strcmp(name, "love") == 0) setEmotion(FaceEmotion::LOVE, label);
        else if (strcmp(name, "listening") == 0) setEmotion(FaceEmotion::LISTENING, label);
        else if (strcmp(name, "thinking") == 0) setEmotion(FaceEmotion::THINKING, label);
        else if (strcmp(name, "speaking") == 0) setEmotion(FaceEmotion::SPEAKING, label);
        else if (strcmp(name, "surprised") == 0 || strcmp(name, "shock") == 0) setEmotion(FaceEmotion::SURPRISED, label);
        else if (strcmp(name, "eyeroll") == 0) setEmotion(FaceEmotion::EYEROLL, label);
        else if (strcmp(name, "pout") == 0) setEmotion(FaceEmotion::POUT, label);
        else if (strcmp(name, "angry") == 0) setEmotion(FaceEmotion::ANGRY, label);
        else if (strcmp(name, "dizzy") == 0) setEmotion(FaceEmotion::DIZZY, label);
        else if (strcmp(name, "sleep") == 0) setEmotion(FaceEmotion::SLEEP, label);
        else setEmotion(FaceEmotion::IDLE, label);
    }

    void update() {
        unsigned long now = millis();
        if (now - _lastFrameMs < 40) return;  // ~25 FPS smooth animation
        _lastFrameMs = now;
        _tick++;

        // Smooth easing towards target eye sizes & gaze
        _lw += (_tlw - _lw) * 0.28f;
        _lh += (_tlh - _lh) * 0.28f;
        _rw += (_trw - _rw) * 0.28f;
        _rh += (_trh - _rh) * 0.28f;
        _lookX += (_tLookX - _lookX) * 0.18f;
        _lookY += (_tLookY - _lookY) * 0.18f;

        // Playful random stealth glances in IDLE & THINKING
        if (_emotion == FaceEmotion::IDLE && now >= _nextGlanceMs) {
            int r = esp_random() % 6;
            if (r == 0) { _tLookX = -18; _tLookY = -4; }
            else if (r == 1) { _tLookX = 18; _tLookY = -4; }
            else if (r == 2) { _tLookX = -12; _tLookY = -14; }
            else if (r == 3) { _tLookX = 12; _tLookY = 6; }
            else { _tLookX = 0; _tLookY = 0; }
            _nextGlanceMs = now + 1800 + (esp_random() % 2600);
        } else if (_emotion == FaceEmotion::THINKING && now >= _nextGlanceMs) {
            _tLookX = (_tLookX >= 0) ? -14 : 14;
            _tLookY = -12;
            _nextGlanceMs = now + 1200;
        }

        // Crisp blink in natural open-eye states
        if (_emotion == FaceEmotion::IDLE || _emotion == FaceEmotion::LISTENING || _emotion == FaceEmotion::SPEAKING) {
            if (_blinkStage == 0 && now >= _nextBlinkMs) {
                _blinkStage = 1;
            } else if (_blinkStage == 1) {
                _blinkOpen -= 0.38f;
                if (_blinkOpen <= 0.08f) {
                    _blinkOpen = 0.08f;
                    _blinkStage = 2;
                }
            } else if (_blinkStage == 2) {
                _blinkOpen += 0.38f;
                if (_blinkOpen >= 1.0f) {
                    _blinkOpen = 1.0f;
                    _blinkStage = 0;
                    _nextBlinkMs = now + 2200 + (esp_random() % 2800);
                }
            }
        } else {
            _blinkOpen = 1.0f;
            _blinkStage = 0;
        }

        render();
    }

    void render() {
        int cx = LCD_WIDTH / 2;
        int cy = LCD_HEIGHT / 2;
        int lx = cx - 48 + (int)_lookX;
        int rx = cx + 48 + (int)_lookX;
        int ey = cy - 12 + (int)_lookY;

        int curLH = (int)(_lh * _blinkOpen);
        int curRH = (int)(_rh * _blinkOpen);
        int curLW = (int)_lw;
        int curRW = (int)_rw;

        _canvas.fillScreen(_colBg);

        switch (_emotion) {
            case FaceEmotion::HAPPY: {
                int bounce = (int)(sinf(_tick * 0.35f) * 5.0f);
                drawEyeBlock(lx, ey + bounce, curLW, curLH, 28, _colMain);
                drawEyeBlock(rx, ey + bounce, curRW, curRH, 28, _colMain);
                // Carve crescent happy smile eyes
                _canvas.fillCircle(lx, ey + bounce + 36, 40, _colBg);
                _canvas.fillCircle(rx, ey + bounce + 36, 40, _colBg);
                break;
            }

            case FaceEmotion::SMIRK: {
                int bob = (int)(sinf(_tick * 0.2f) * 2.0f);
                drawEyeBlock(lx, ey + bob + 4, curLW, curLH, 18, _colMain);
                drawEyeBlock(rx, ey + bob - 4, curRW, curRH, 20, _colMain);
                // Mischievous slanted top eyelids
                _canvas.fillTriangle(lx - 38, ey + bob - 28, lx + 38, ey + bob - 28, lx + 38, ey + bob - 2, _colBg);
                _canvas.fillTriangle(rx - 38, ey + bob - 42, rx + 38, ey + bob - 42, rx - 38, ey + bob - 14, _colBg);
                // Cheeky slanted smirk mouth
                drawThickLine(cx - 14, cy + 56, cx + 6, cy + 60, 5, _colMain);
                drawThickLine(cx + 6, cy + 60, cx + 22, cy + 46, 5, _colMain);
                break;
            }

            case FaceEmotion::WINK: {
                int bob = (int)(sinf(_tick * 0.25f) * 3.0f);
                drawEyeBlock(lx, ey + bob, curLW, curLH, 20, _colMain);
                // Crisp '>' playful wink on right eye
                drawThickLine(rx - 22, ey + bob + 2, rx + 20, ey + bob - 14, 7, _colMain);
                drawThickLine(rx - 22, ey + bob + 2, rx + 20, ey + bob + 18, 7, _colMain);
                // Small cheeky smile
                drawThickLine(cx - 10, cy + 54, cx + 12, cy + 50, 4, _colMain);
                break;
            }

            case FaceEmotion::LOVE: {
                int pulse = (int)(sinf(_tick * 0.30f) * 4.0f);
                drawHeartEye(lx, ey, 26 + pulse, _colMain);
                drawHeartEye(rx, ey, 26 + pulse, _colMain);
                break;
            }

            case FaceEmotion::SURPRISED: {
                int jitter = (_tick % 4 < 2) ? -2 : 2;
                drawEyeBlock(lx + jitter, ey, curLW, curLH, 34, _colMain);
                drawEyeBlock(rx + jitter, ey, curRW, curRH, 34, _colMain);
                // Tiny inner pupil cutout for dramatic shock
                _canvas.fillCircle(lx + jitter, ey, 11, _colBg);
                _canvas.fillCircle(rx + jitter, ey, 11, _colBg);
                // Small 'o' mouth
                _canvas.fillCircle(cx, cy + 60, 10, _colMain);
                _canvas.fillCircle(cx, cy + 60, 5, _colBg);
                break;
            }

            case FaceEmotion::EYEROLL: {
                drawEyeBlock(lx, ey, curLW, curLH, 20, _colMain);
                drawEyeBlock(rx, ey, curRW, curRH, 20, _colMain);
                // Flat half-shut horizontal eyelids
                _canvas.fillRect(lx - 38, ey - 38, 76, 36, _colBg);
                _canvas.fillRect(rx - 38, ey - 38, 76, 36, _colBg);
                // Deadpan straight mouth
                _canvas.fillRoundRect(cx - 18, cy + 54, 36, 6, 3, _colMain);
                break;
            }

            case FaceEmotion::POUT: {
                int shiver = (_tick % 6 < 3) ? -1 : 1;
                drawEyeBlock(lx, ey + shiver, curLW, curLH, 20, _colMain);
                drawEyeBlock(rx, ey + shiver, curRW, curRH, 20, _colMain);
                // Sad drooping outer corners (八 shape)
                _canvas.fillTriangle(lx - 38, ey - 38, lx + 38, ey - 38, lx - 38, ey + 2, _colBg);
                _canvas.fillTriangle(rx - 38, ey - 38, rx + 38, ey - 38, rx + 38, ey + 2, _colBg);
                // Small inverted pout arc
                drawThickLine(cx - 14, cy + 60, cx, cy + 52, 4, _colMain);
                drawThickLine(cx, cy + 52, cx + 14, cy + 60, 4, _colMain);
                break;
            }

            case FaceEmotion::ANGRY: {
                int shake = (_tick % 4 < 2) ? -2 : 2;
                drawEyeBlock(lx + shake, ey, curLW, curLH, 18, _colMain);
                drawEyeBlock(rx + shake, ey, curRW, curRH, 18, _colMain);
                // Sharp inward V-slanted angry brow cuts
                _canvas.fillTriangle(lx - 38, ey - 40, lx + 38, ey - 40, lx + 38, ey + 6, _colBg);
                _canvas.fillTriangle(rx - 38, ey - 40, rx + 38, ey - 40, rx - 38, ey + 6, _colBg);
                // Gritted zigzag mouth
                drawThickLine(cx - 18, cy + 58, cx - 6, cy + 50, 4, _colMain);
                drawThickLine(cx - 6, cy + 50, cx + 6, cy + 58, 4, _colMain);
                drawThickLine(cx + 6, cy + 58, cx + 18, cy + 50, 4, _colMain);
                break;
            }

            case FaceEmotion::DIZZY: {
                int sway = (int)(sinf(_tick * 0.35f) * 6.0f);
                // Crisp 'X' dizzy eyes
                drawThickLine(lx - 20, ey - 20 + sway, lx + 20, ey + 20 + sway, 7, _colMain);
                drawThickLine(lx + 20, ey - 20 + sway, lx - 20, ey + 20 + sway, 7, _colMain);
                drawThickLine(rx - 20, ey - 20 - sway, rx + 20, ey + 20 - sway, 7, _colMain);
                drawThickLine(rx + 20, ey - 20 - sway, rx - 20, ey + 20 - sway, 7, _colMain);
                // Tiny amber dizzy accent dot orbiting below
                int dx = (int)(cosf(_tick * 0.4f) * 16.0f);
                _canvas.fillCircle(cx + dx, cy + 58, 5, _colAccent);
                break;
            }

            case FaceEmotion::SLEEP: {
                int breath = (int)(sinf(_tick * 0.12f) * 3.0f);
                drawEyeBlock(lx, ey + breath, curLW, 10, 5, _colDim);
                drawEyeBlock(rx, ey + breath, curRW, 10, 5, _colDim);
                // Floating minimal 'z' indicator
                int zOff = (_tick / 2) % 22;
                _canvas.setTextColor(_colDim);
                _canvas.setFont(&fonts::Font2);
                _canvas.drawString("z", cx + 64, ey - 42 - zOff);
                break;
            }

            default: {
                // IDLE, LISTENING, THINKING, SPEAKING
                int bob = (_emotion == FaceEmotion::SPEAKING) ? (int)(sinf(_tick * 0.45f) * 3.0f) : 0;
                drawEyeBlock(lx, ey + bob, curLW, curLH, 20, _colMain);
                drawEyeBlock(rx, ey + bob, curRW, curRH, 20, _colMain);

                if (_emotion == FaceEmotion::LISTENING) {
                    int barW = 28 + (int)(fabsf(sinf(_tick * 0.35f)) * 24.0f);
                    _canvas.fillRoundRect(cx - barW / 2, cy + 62, barW, 6, 3, _colMain);
                } else if (_emotion == FaceEmotion::THINKING) {
                    // Subtle single-accent 3 pulsing amber dots
                    for (int i = 0; i < 3; i++) {
                        bool lit = ((_tick / 5) % 3 == i);
                        _canvas.fillCircle(cx - 20 + i * 20, cy + 62, lit ? 5 : 3, lit ? _colAccent : _colDim);
                    }
                } else if (_emotion == FaceEmotion::SPEAKING) {
                    int mh = 8 + (int)(fabsf(sinf(_tick * 0.55f)) * 14.0f);
                    _canvas.fillRoundRect(cx - 18, cy + 60 - mh / 2, 36, mh, mh / 2, _colMain);
                }
                break;
            }
        }

        _canvas.pushSprite(0, 0);
    }
};
