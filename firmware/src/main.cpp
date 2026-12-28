#include <Arduino.h>
#include <WiFi.h>
#include <WebSocketsClient.h>
#include <ArduinoJson.h>
#include "mbedtls/base64.h"
#include "board_config.h"
#include "ble_prov.h"

#if ENABLE_CAMERA
#include "esp_camera.h"
#endif

#if ENABLE_AUDIO
#include <driver/i2s_std.h>
static i2s_chan_handle_t rx_chan = nullptr;
static i2s_chan_handle_t tx_chan = nullptr;

// Voice Activity Detection (VAD) parameters for hands-free "你好，小唛" & long speech
static const int AUDIO_FRAME_SAMPLES = 512;  // 32ms at 16kHz
static const int PRE_ROLL_FRAMES = 12;       // 384ms pre-roll so first syllable isn't clipped
static const int VAD_TRIGGER_FRAMES = 3;     // ~96ms sustained voice to start
static const int VAD_SHORT_SILENCE = 34;     // ~1.09s silence (covers natural pause after "你好小唛")
static const int VAD_LONG_SILENCE = 44;      // ~1.40s silence for long speech (>=3s)
static const int MAX_VAD_FRAMES = 940;       // ~30s max single utterance for long speech!

static int16_t preRollBuf[PRE_ROLL_FRAMES][AUDIO_FRAME_SAMPLES];
static int preRollIdx = 0;
static int vadLoudFrames = 0;
static int vadSilentFrames = 0;
static int vadRecordedFrames = 0;
static float noiseFloor = 120.0f;            // Adaptive ambient noise floor (after DC removal)
static float vadPeakEnergy = 0.0f;           // Peak voice energy during current utterance
#endif

#if ENABLE_DISPLAY
#include "face_ui.h"
CuteFaceUI faceUI;
void bleWaitTick() {
    faceUI.update();
}
#else
void bleWaitTick() {}
#endif

XiaoMaiProvisioner provisioner;

WebSocketsClient webSocket;
bool wsConnected = false;
bool cameraReady = false;
bool isRecording = false;
bool isButtonRecording = false;
bool isThinking = false;
bool isSpeaking = false;
bool camBtnSupported = false;
bool lastCamBtnState = HIGH;
unsigned long speakEndCooldownMs = 0;

static String serialLineBuf;

#if ENABLE_DISPLAY
void initDisplay() {
    faceUI.init();
    faceUI.setEmotion(FaceEmotion::IDLE, "Connecting Wi-Fi...");
}
#endif

#if ENABLE_CAMERA
bool initCamera() {
    camera_config_t config = {};
    config.ledc_channel = LEDC_CHANNEL_0;
    config.ledc_timer = LEDC_TIMER_0;
    config.pin_d0 = CAM_PIN_Y2;
    config.pin_d1 = CAM_PIN_Y3;
    config.pin_d2 = CAM_PIN_Y4;
    config.pin_d3 = CAM_PIN_Y5;
    config.pin_d4 = CAM_PIN_Y6;
    config.pin_d5 = CAM_PIN_Y7;
    config.pin_d6 = CAM_PIN_Y8;
    config.pin_d7 = CAM_PIN_Y9;
    config.pin_xclk = CAM_PIN_XCLK;
    config.pin_pclk = CAM_PIN_PCLK;
    config.pin_vsync = CAM_PIN_VSYNC;
    config.pin_href = CAM_PIN_HREF;
    config.pin_sccb_sda = CAM_PIN_SIOD;
    config.pin_sccb_scl = CAM_PIN_SIOC;
    config.pin_pwdn = CAM_PIN_PWDN;
    config.pin_reset = CAM_PIN_RESET;
    config.xclk_freq_hz = 20000000;
    config.pixel_format = PIXFORMAT_JPEG;
    config.frame_size = FRAMESIZE_CIF;  // 400x296: crisp for VLM, ~8-14KB JPEG for fast WS upload
    config.jpeg_quality = 18;
    config.fb_count = 2;
    config.fb_location = CAMERA_FB_IN_PSRAM;
    config.grab_mode = CAMERA_GRAB_LATEST;

    esp_err_t err = esp_camera_init(&config);
    if (err != ESP_OK) {
        Serial.printf("[CAM] Init failed (0x%x) - check camera ribbon\n", err);
        cameraReady = false;
        return false;
    }
    cameraReady = true;
    Serial.println("[CAM] Ready (CIF JPEG in PSRAM)");
    return true;
}

void sendImageError(const char* reason) {
    Serial.printf("[CAM] Error: %s\n", reason);
    isThinking = false;
#if ENABLE_DISPLAY
    faceUI.setEmotion(FaceEmotion::IDLE, "Camera Error");
#endif
    if (wsConnected) {
        JsonDocument doc;
        doc["type"] = "image_error";
        doc["message"] = reason;
        String out;
        serializeJson(doc, out);
        webSocket.sendTXT(out);
    }
}

void captureAndSendImage(const char* prompt = "") {
    if (!cameraReady) {
        // Retry init once in case ribbon was seated or power stabilized after boot
        if (!initCamera()) {
            sendImageError("摄像头未初始化，请检查摄像头排线是否插紧");
            return;
        }
    }

#if ENABLE_DISPLAY
    faceUI.setEmotion(FaceEmotion::SURPRISED, "Capturing Photo...");
#endif
    // Flush one stale frame from the 2-buffer queue so we always get the live scene
    camera_fb_t* stale = esp_camera_fb_get();
    if (stale) {
        esp_camera_fb_return(stale);
    }

    camera_fb_t* fb = esp_camera_fb_get();
    if (!fb) {
        sendImageError("摄像头拍照失败");
        return;
    }

    size_t outLen = 0;
    size_t b64Cap = ((fb->len + 2) / 3) * 4 + 4;
    const char* prefix1 = "{\"type\":\"image\",\"prompt\":\"";
    const char* prefix2 = "\",\"data\":\"";
    const char* suffix = "\"}";
    size_t promptLen = strlen(prompt);
    size_t totalCap = strlen(prefix1) + promptLen + strlen(prefix2) + b64Cap + strlen(suffix) + 8;

    // Assemble the full JSON payload directly in PSRAM to avoid internal DRAM exhaustion
    char* jsonBuf = (char*)ps_malloc(totalCap);
    if (!jsonBuf) {
        esp_camera_fb_return(fb);
        sendImageError("PSRAM 内存分配失败");
        return;
    }

    size_t pos = 0;
    memcpy(jsonBuf + pos, prefix1, strlen(prefix1)); pos += strlen(prefix1);
    memcpy(jsonBuf + pos, prompt, promptLen); pos += promptLen;
    memcpy(jsonBuf + pos, prefix2, strlen(prefix2)); pos += strlen(prefix2);

    int encRes = mbedtls_base64_encode(
        (unsigned char*)(jsonBuf + pos), b64Cap, &outLen, fb->buf, fb->len
    );
    size_t jpegBytes = fb->len;
    esp_camera_fb_return(fb);

    if (encRes == 0) {
        pos += outLen;
        memcpy(jsonBuf + pos, suffix, strlen(suffix)); pos += strlen(suffix);
        jsonBuf[pos] = '\0';
        bool ok = webSocket.sendTXT((uint8_t*)jsonBuf, pos);
        Serial.printf("[CAM] Sent JPEG (%u bytes, WS payload %u bytes, ok=%d)\n",
                      (unsigned)jpegBytes, (unsigned)pos, ok ? 1 : 0);
        if (!ok) {
            sendImageError("图片通过 WebSocket 发送失败");
        }
    } else {
        sendImageError("图片 Base64 编码失败");
    }
    free(jsonBuf);
}
#endif

#if ENABLE_AUDIO
void initAudio() {
    // I2S0: INMP441 Microphone RX — MUST use 32-bit slot width for INMP441!
    i2s_chan_config_t rx_chan_cfg = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
    i2s_new_channel(&rx_chan_cfg, nullptr, &rx_chan);
    i2s_std_config_t rx_std_cfg = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(AUDIO_SAMPLE_RATE),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_MONO),
        .gpio_cfg = {
            .mclk = I2S_GPIO_UNUSED,
            .bclk = (gpio_num_t)I2S_MIC_SCK,
            .ws = (gpio_num_t)I2S_MIC_WS,
            .dout = I2S_GPIO_UNUSED,
            .din = (gpio_num_t)I2S_MIC_SD,
            .invert_flags = {false, false, false},
        },
    };
    rx_std_cfg.slot_cfg.slot_mask = I2S_STD_SLOT_LEFT;
    i2s_channel_init_std_mode(rx_chan, &rx_std_cfg);
    i2s_channel_enable(rx_chan);

    // I2S1: MAX98357A Speaker TX — 16kHz 16-bit Mono (keep disabled when idle to prevent DMA loop noise!)
    i2s_chan_config_t tx_chan_cfg = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_1, I2S_ROLE_MASTER);
    tx_chan_cfg.auto_clear = true;
    i2s_new_channel(&tx_chan_cfg, &tx_chan, nullptr);
    i2s_std_config_t tx_std_cfg = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(AUDIO_SAMPLE_RATE),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_MONO),
        .gpio_cfg = {
            .mclk = I2S_GPIO_UNUSED,
            .bclk = (gpio_num_t)I2S_SPK_BCLK,
            .ws = (gpio_num_t)I2S_SPK_LRC,
            .dout = (gpio_num_t)I2S_SPK_DOUT,
            .din = I2S_GPIO_UNUSED,
            .invert_flags = {false, false, false},
        },
    };
    i2s_channel_init_std_mode(tx_chan, &tx_std_cfg);
    // Keep TX disabled until audio_start arrives so MAX98357A is dead silent when idle
    Serial.println("[AUDIO] I2S Mic (INMP441 32-bit) + Speaker (MAX98357A auto_clear) initialized");
}

static bool txEnabled = false;

void startSpeakerTx() {
    if (tx_chan && !txEnabled) {
        i2s_channel_enable(tx_chan);
        txEnabled = true;
    }
}

void stopSpeakerTx() {
    if (tx_chan && txEnabled) {
        static const int16_t silence[256] = {0};
        size_t written = 0;
        i2s_channel_write(tx_chan, silence, sizeof(silence), &written, 50);
        i2s_channel_disable(tx_chan);
        txEnabled = false;
    }
}

// Read one 512-sample frame from INMP441 (32-bit -> DC-removed 16-bit) and return AC voice energy
int readMicFrame(int16_t* outPcm16) {
    static int32_t raw32[AUDIO_FRAME_SAMPLES];
    size_t bytesRead = 0;
    if (i2s_channel_read(rx_chan, raw32, sizeof(raw32), &bytesRead, 40) != ESP_OK || bytesRead == 0) {
        return -1;
    }
    int count = bytesRead / sizeof(int32_t);

    // 1. Compute frame DC offset (INMP441 has a large built-in DC bias!)
    int64_t dcSum = 0;
    for (int i = 0; i < count; i++) {
        dcSum += (raw32[i] >> 13);
    }
    int32_t dcMean = (int32_t)(dcSum / count);

    // 2. Subtract DC offset, clamp to int16, and compute real AC voice energy
    int64_t energySum = 0;
    for (int i = 0; i < count; i++) {
        int32_t s = (raw32[i] >> 13) - dcMean;
        if (s > 32767) s = 32767;
        else if (s < -32768) s = -32768;
        outPcm16[i] = (int16_t)s;
        energySum += abs(s);
    }
    return (int)(energySum / count);
}
#endif

void onWebSocketEvent(WStype_t type, uint8_t* payload, size_t length) {
    switch (type) {
        case WStype_CONNECTED:
            wsConnected = true;
            isThinking = false;
            isSpeaking = false;
            Serial.println("[WS] Connected to desktop AI server!");
#if ENABLE_DISPLAY
            faceUI.setEmotion(FaceEmotion::HAPPY, "XiaoMai Online!");
#endif
            break;
        case WStype_DISCONNECTED:
            wsConnected = false;
            isRecording = false;
            isButtonRecording = false;
            isThinking = false;
            isSpeaking = false;
#if ENABLE_AUDIO
            stopSpeakerTx();
#endif
            Serial.println("[WS] Disconnected, retrying...");
#if ENABLE_DISPLAY
            faceUI.setEmotion(FaceEmotion::SLEEP, "Reconnecting...");
#endif
            break;
        case WStype_TEXT: {
            JsonDocument doc;
            if (deserializeJson(doc, payload, length) != DeserializationError::Ok) break;
            const char* msgType = doc["type"] | "";
            if (strcmp(msgType, "state") == 0) {
                const char* st = doc["state"] | "idle";
                const char* emo = doc["emotion"] | "";
                Serial.printf("[STATE] %s (emo=%s)\n", st, emo);
                isThinking = (strcmp(st, "thinking") == 0);
                if (strcmp(st, "idle") == 0 || strcmp(st, "sleep") == 0) {
                    isSpeaking = false;
                    isThinking = false;
                }
#if ENABLE_DISPLAY
                if (strcmp(st, "listening") == 0) faceUI.setEmotion(FaceEmotion::LISTENING);
                else if (strcmp(st, "thinking") == 0) faceUI.setEmotion(FaceEmotion::THINKING);
                else if (strcmp(st, "speaking") == 0) {
                    if (emo[0] != '\0') faceUI.setEmotionByName(emo, "Speaking...");
                    else faceUI.setEmotion(FaceEmotion::SPEAKING);
                } else if (strcmp(st, "sleep") == 0) faceUI.setEmotion(FaceEmotion::SLEEP);
                else {
                    if (emo[0] != '\0') faceUI.setEmotionByName(emo);
                    else faceUI.setEmotion(FaceEmotion::IDLE);
                }
#endif
            } else if (strcmp(msgType, "emotion") == 0) {
#if ENABLE_DISPLAY
                const char* emo = doc["emotion"] | "idle";
                const char* lbl = doc["label"] | "";
                faceUI.setEmotionByName(emo, lbl);
#endif
            } else if (strcmp(msgType, "asr_text") == 0) {
                Serial.printf("[YOU] %s\n", doc["text"] | "");
            } else if (strcmp(msgType, "reply_text") == 0) {
                Serial.printf("[AI] %s\n", doc["text"] | "");
            } else if (strcmp(msgType, "audio_start") == 0) {
                isSpeaking = true;
                isThinking = false;
                if (!isButtonRecording) {
                    isRecording = false;  // Abort any in-flight VAD recording to avoid echo feedback
                    vadLoudFrames = 0;
                    vadSilentFrames = 0;
                }
#if ENABLE_AUDIO
                startSpeakerTx();
#endif
            } else if (strcmp(msgType, "audio_end") == 0) {
                isSpeaking = false;
#if ENABLE_AUDIO
                stopSpeakerTx();
#endif
                speakEndCooldownMs = millis() + 800;  // 800ms echo guard after speaker finishes
            } else if (strcmp(msgType, "capture_image") == 0) {
#if ENABLE_CAMERA
                captureAndSendImage();
#endif
            }
            break;
        }
        case WStype_BIN:
#if ENABLE_AUDIO
            if (isSpeaking && length > 0 && tx_chan) {
                size_t written = 0;
                i2s_channel_write(tx_chan, payload, length, &written, 200);
            }
#endif
            break;
        default:
            break;
    }
}

void setup() {
    Serial.begin(115200);
    delay(300);
    Serial.println("\n=== ESP32-S3 Local AI Chatbot (S3-CAM-DevPro V2.0) ===");
    Serial.printf("PSRAM: %u bytes free\n", (unsigned)ESP.getFreePsram());

    pinMode(PIN_PTT_BUTTON, INPUT_PULLUP);
    // GPIO46 on ESP32-S3 has no internal pull-up; only enable BUTTON2 if externally pulled HIGH
    pinMode(PIN_CAM_BUTTON, INPUT);
    camBtnSupported = (digitalRead(PIN_CAM_BUTTON) == HIGH);
    Serial.printf("[BTN] BUTTON2 (GPIO%d) external pull-up: %s\n",
                  PIN_CAM_BUTTON, camBtnSupported ? "detected" : "not present (use voice or /cam)");

#if ENABLE_DISPLAY
    initDisplay();
#endif

#if ENABLE_CAMERA
    initCamera();
#endif

#if ENABLE_AUDIO
    initAudio();
#endif

    WiFi.mode(WIFI_STA);
    ProvisionedConfig provCfg = provisioner.loadConfig();

    // Check if user requested BLE provisioning (via triple-click reboot or holding BUTTON1 at boot)
    Preferences bootPrefs;
    bootPrefs.begin("xiaomai", false);
    bool forceBle = bootPrefs.getBool("force_ble", false);
    if (forceBle) bootPrefs.putBool("force_ble", false);
    bootPrefs.end();

    if (!forceBle && digitalRead(PIN_PTT_BUTTON) == LOW) {
        delay(1200);
        if (digitalRead(PIN_PTT_BUTTON) == LOW) {
            forceBle = true;
            Serial.println("[BTN] BUTTON1 held at boot -> entering BLE provisioning mode");
        }
    }

    bool remoteMode = false;
    if (forceBle) {
#if ENABLE_DISPLAY
        faceUI.setEmotion(FaceEmotion::WINK, "BLE Setup...");
#endif
        provCfg = provisioner.runProvisioningLoop(bleWaitTick);
        remoteMode = provCfg.remote;
    } else {
        int n = WiFi.scanNetworks();
        struct Candidate { String ssid; String pass; bool remote; };
        Candidate cands[4];
        int cn = 0;

        auto hasSeen = [&](const String& target) -> bool {
            if (target.length() == 0) return false;
            for (int i = 0; i < n; i++) {
                if (WiFi.SSID(i) == target) return true;
            }
            return false;
        };

        // Priority: 1. App-provisioned NVS Wi-Fi, 2. Home Wi-Fi, 3. Hotspot
        if (provCfg.hasWifi && hasSeen(provCfg.ssid)) {
            cands[cn++] = {provCfg.ssid, provCfg.pass, provCfg.remote};
        }
        if (hasSeen(WIFI_SSID)) {
            cands[cn++] = {WIFI_SSID, WIFI_PASSWORD, false};
        }
        if (hasSeen(WIFI_SSID_ALT)) {
            cands[cn++] = {WIFI_SSID_ALT, WIFI_PASSWORD, false};
        }
        if (WIFI_SSID_HOTSPOT[0] != '\0' && hasSeen(WIFI_SSID_HOTSPOT)) {
            cands[cn++] = {WIFI_SSID_HOTSPOT, WIFI_PASSWORD_HOTSPOT, true};
        }

        for (int i = 0; i < cn && WiFi.status() != WL_CONNECTED; i++) {
            Serial.printf("[WiFi] Connecting to 2.4GHz SSID: %s", cands[i].ssid.c_str());
            WiFi.disconnect(true);
            delay(150);
            WiFi.begin(cands[i].ssid.c_str(), cands[i].pass.c_str());
            unsigned long t0 = millis();
            while (WiFi.status() != WL_CONNECTED && millis() - t0 < 12000) {
                delay(400);
                Serial.print(".");
            }
            Serial.println();
            if (WiFi.status() == WL_CONNECTED) {
                remoteMode = cands[i].remote;
            }
        }

        // Auto-fallback to BLE Wi-Fi provisioning if no saved network connected
        if (WiFi.status() != WL_CONNECTED) {
            Serial.println("[WiFi] No saved Wi-Fi available -> starting BLE provisioning");
#if ENABLE_DISPLAY
            faceUI.setEmotion(FaceEmotion::WINK, "BLE Setup...");
#endif
            provCfg = provisioner.runProvisioningLoop(bleWaitTick);
            remoteMode = provCfg.remote;
        }
    }

    Serial.printf("[WiFi] Connected! IP: %s (%s mode)\n", WiFi.localIP().toString().c_str(),
                  remoteMode ? "REMOTE" : "HOME");

#if ENABLE_DISPLAY
    faceUI.setEmotion(FaceEmotion::IDLE, "Connecting PC...");
#endif

    if (remoteMode && provCfg.remoteHost.length() > 0) {
        static String remotePath;
        remotePath = String(SERVER_WS_PATH) + "?token=" + provCfg.remoteToken;
        Serial.printf("[WS] Remote WSS -> %s%s\n", provCfg.remoteHost.c_str(), SERVER_WS_PATH);
        webSocket.beginSSL(provCfg.remoteHost.c_str(), provCfg.remotePort, remotePath.c_str());
    } else {
        webSocket.begin(SERVER_HOST, SERVER_PORT, SERVER_WS_PATH);
    }
    webSocket.onEvent(onWebSocketEvent);
    webSocket.setReconnectInterval(3000);
    webSocket.enableHeartbeat(15000, 4000, 2);  // keep NAT/mobile links alive and detect dead links
}

static unsigned long wifiLostSinceMs = 0;
static bool prevBtnState = HIGH;
static unsigned long btnDownAtMs = 0;
static int quickClickCount = 0;
static unsigned long lastQuickClickMs = 0;

void loop() {
    // Triple-click BUTTON1 (3 short clicks within 1.2s) -> reboot into BLE Wi-Fi provisioning mode
    bool curBtn = (digitalRead(PIN_PTT_BUTTON) == LOW);
    if (curBtn && prevBtnState == HIGH) {
        btnDownAtMs = millis();
    } else if (!curBtn && prevBtnState == LOW) {
        unsigned long held = millis() - btnDownAtMs;
        if (held > 30 && held < 350) {
            if (millis() - lastQuickClickMs > 1200) quickClickCount = 0;
            quickClickCount++;
            lastQuickClickMs = millis();
            if (quickClickCount >= 3) {
                Serial.println("[BTN] Triple-click detected -> rebooting to BLE provisioning mode");
                Preferences p;
                p.begin("xiaomai", false);
                p.putBool("force_ble", true);
                p.end();
                delay(100);
                ESP.restart();
            }
        }
    }
    prevBtnState = curBtn;

    // If Wi-Fi is lost for 30s (e.g. leaving home), reboot to re-run network selection (home -> hotspot)
    if (WiFi.status() != WL_CONNECTED) {
        if (wifiLostSinceMs == 0) wifiLostSinceMs = millis();
        else if (millis() - wifiLostSinceMs > 30000) ESP.restart();
    } else {
        wifiLostSinceMs = 0;
    }

    webSocket.loop();
#if ENABLE_DISPLAY
    if (!isRecording && !isSpeaking) {
        faceUI.update();
    }
#endif

    // 串口调试：输入中文回车测试对话，输入 /cam 拍照识图
    while (Serial.available()) {
        char c = Serial.read();
        if (c == '\n' || c == '\r') {
            serialLineBuf.trim();
            if (serialLineBuf.length() > 0 && wsConnected) {
                if (serialLineBuf == "/cam") {
#if ENABLE_CAMERA
                    captureAndSendImage("请用简短中文告诉我画面里有什么");
#endif
                } else {
                    JsonDocument doc;
                    doc["type"] = "text";
                    doc["content"] = serialLineBuf;
                    String out;
                    serializeJson(doc, out);
                    webSocket.sendTXT(out);
                }
            }
            serialLineBuf = "";
        } else {
            serialLineBuf += c;
        }
    }

#if ENABLE_CAMERA
    // BUTTON2 (GPIO46): 仅当检测到外部上拉时启用短按一键拍照识图
    if (camBtnSupported) {
        bool camBtn = digitalRead(PIN_CAM_BUTTON);
        if (lastCamBtnState == HIGH && camBtn == LOW && wsConnected && !isRecording && !isSpeaking && !isThinking) {
            delay(40);
            if (digitalRead(PIN_CAM_BUTTON) == LOW) {
                captureAndSendImage("请用简短中文告诉我眼前看到了什么");
            }
        }
        lastCamBtnState = camBtn;
    }
#endif

#if ENABLE_AUDIO
    if (!wsConnected || !rx_chan) return;

    bool btnPressed = (digitalRead(PIN_PTT_BUTTON) == LOW);

    // 1. 按键打断或强制按住说话（无需唤醒词）
    if (btnPressed && !isRecording) {
        isSpeaking = false;
        isThinking = false;
        stopSpeakerTx();
        isRecording = true;
        isButtonRecording = true;
        vadRecordedFrames = 0;
        webSocket.sendTXT("{\"type\":\"start_audio\",\"sample_rate\":16000,\"force\":true}");
        Serial.println("[MIC] Button PTT started");
    } else if (!btnPressed && isButtonRecording) {
        isRecording = false;
        isButtonRecording = false;
        webSocket.sendTXT("{\"type\":\"end_audio\"}");
        Serial.println("[MIC] Button PTT ended");
    }

    // AI 正在思考或说话时，暂停本地 VAD 录音防止回声自激
    if ((isSpeaking || isThinking || millis() < speakEndCooldownMs) && !isButtonRecording) {
        return;
    }

    int16_t frame[AUDIO_FRAME_SAMPLES];
    int energy = readMicFrame(frame);
    if (energy < 0) return;

    int startThresh = max(320, (int)(noiseFloor * 2.4f + 200.0f));
    int stopThresh = max(180, (int)(noiseFloor * 1.4f + 100.0f));

    if (isRecording) {
        webSocket.sendBIN((uint8_t*)frame, sizeof(frame));
        vadRecordedFrames++;

        // 如果是免按键 VAD 触发的录音，使用“相对峰值衰减 + 动态静音时长”精准结束
        if (!isButtonRecording) {
            if ((float)energy > vadPeakEnergy) {
                vadPeakEnergy = (float)energy;
            } else {
                vadPeakEnergy *= 0.996f;  // Gentle decay so soft trailing words stay above cutoff
            }
            int dynamicStopThresh = max(stopThresh, (int)(vadPeakEnergy * 0.18f));
            int neededSilence = (vadRecordedFrames < 95) ? VAD_SHORT_SILENCE : VAD_LONG_SILENCE;

            if (energy < dynamicStopThresh) {
                vadSilentFrames++;
            } else {
                vadSilentFrames = 0;
            }
            if (vadSilentFrames >= neededSilence || vadRecordedFrames >= MAX_VAD_FRAMES) {
                isRecording = false;
                vadLoudFrames = 0;
                vadSilentFrames = 0;
                webSocket.sendTXT("{\"type\":\"end_audio\"}");
                Serial.printf("[VAD] Speech ended (%d frames, peak=%.0f, thresh=%d, floor=%.0f)\n",
                              vadRecordedFrames, vadPeakEnergy, dynamicStopThresh, noiseFloor);
            }
        }
    } else {
        // 待机监听：存入前置缓冲并平滑更新环境底噪
        memcpy(preRollBuf[preRollIdx], frame, sizeof(frame));
        preRollIdx = (preRollIdx + 1) % PRE_ROLL_FRAMES;

        if (energy > startThresh) {
            vadLoudFrames++;
            if (vadLoudFrames >= VAD_TRIGGER_FRAMES) {
                isRecording = true;
                isButtonRecording = false;
                vadSilentFrames = 0;
                vadRecordedFrames = 0;
                vadPeakEnergy = (float)energy;
                Serial.printf("[VAD] Voice detected (energy=%d, thresh=%d, floor=%.0f)\n", energy, startThresh, noiseFloor);
                webSocket.sendTXT("{\"type\":\"start_audio\",\"sample_rate\":16000,\"force\":false}");
                // 先补发 320ms 前置缓冲，防止“你好”第一个字被切掉
                for (int i = 0; i < PRE_ROLL_FRAMES; i++) {
                    int idx = (preRollIdx + i) % PRE_ROLL_FRAMES;
                    webSocket.sendBIN((uint8_t*)preRollBuf[idx], sizeof(frame));
                }
            }
        } else {
            vadLoudFrames = 0;
            // Smoothly adapt ambient noise floor when idle
            noiseFloor = noiseFloor * 0.96f + (float)energy * 0.04f;
        }
    }
#endif
}
