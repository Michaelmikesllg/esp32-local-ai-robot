#pragma once
#include <Arduino.h>
#include <WiFi.h>
#include <Preferences.h>
#include <ArduinoJson.h>
#include <NimBLEDevice.h>
#include "board_config.h"

// ============================================================================
// XiaoMai BLE Wi-Fi Provisioning Service (NimBLE-Arduino 2.x, ultra-lightweight)
// ============================================================================
#define BLE_PROV_DEVICE_NAME     "XiaoMai-Setup"
#define BLE_PROV_SERVICE_UUID    "4fafc201-1fb5-459e-8fcc-c5c9c331914b"
#define BLE_CHAR_SCAN_UUID       "beb5483e-36e1-4688-b7f5-ea07361b26a8"  // READ: nearby 2.4GHz Wi-Fi JSON
#define BLE_CHAR_CONFIG_UUID     "beb5483e-36e1-4688-b7f5-ea07361b26a9"  // WRITE: {"ssid","pass","remote","host","token"}
#define BLE_CHAR_STATUS_UUID     "beb5483e-36e1-4688-b7f5-ea07361b26aa"  // READ | NOTIFY: provisioning status JSON

struct ProvisionedConfig {
    String ssid;
    String pass;
    bool remote = true;
    String remoteHost;
    uint16_t remotePort = REMOTE_PORT;
    String remoteToken;
    bool hasWifi = false;
};

class XiaoMaiProvisioner {
    Preferences _prefs;
    NimBLEServer* _server = nullptr;
    NimBLECharacteristic* _scanChar = nullptr;
    NimBLECharacteristic* _configChar = nullptr;
    NimBLECharacteristic* _statusChar = nullptr;

    volatile bool _pendingConfig = false;
    String _rxJson;

    class ConfigWriteCallback : public NimBLECharacteristicCallbacks {
        XiaoMaiProvisioner* _owner;
    public:
        explicit ConfigWriteCallback(XiaoMaiProvisioner* owner) : _owner(owner) {}
        void onWrite(NimBLECharacteristic* pChar, NimBLEConnInfo& connInfo) override {
            (void)connInfo;
            std::string val = pChar->getValue();
            if (!val.empty()) {
                _owner->_rxJson = String(val.c_str());
                _owner->_pendingConfig = true;
            }
        }
    };

    class ServerCallbacks : public NimBLEServerCallbacks {
    public:
        void onDisconnect(NimBLEServer* pServer, NimBLEConnInfo& connInfo, int reason) override {
            (void)pServer;
            (void)connInfo;
            (void)reason;
            NimBLEDevice::startAdvertising();
        }
    };

    void notifyStatus(const char* state, const char* detailKey = nullptr, const char* detailVal = nullptr) {
        if (!_statusChar) return;
        JsonDocument doc;
        doc["state"] = state;
        doc["mac"] = WiFi.macAddress();
        if (detailKey && detailVal) {
            doc[detailKey] = detailVal;
        }
        String out;
        serializeJson(doc, out);
        _statusChar->setValue(out.c_str());
        _statusChar->notify();
        Serial.printf("[BLE-PROV] Status -> %s\n", out.c_str());
    }

    String scanNearbyWifiJson() {
        WiFi.mode(WIFI_STA);
        WiFi.disconnect(true);
        delay(100);
        int n = WiFi.scanNetworks(false, false);
        JsonDocument doc;
        JsonArray arr = doc.to<JsonArray>();
        int added = 0;
        for (int i = 0; i < n && added < 10; i++) {
            String s = WiFi.SSID(i);
            if (s.length() == 0) continue;
            bool dup = false;
            for (JsonObject item : arr) {
                if (item["s"] == s) { dup = true; break; }
            }
            if (dup) continue;
            JsonObject obj = arr.add<JsonObject>();
            obj["s"] = s;
            obj["r"] = WiFi.RSSI(i);
            added++;
        }
        String out;
        serializeJson(doc, out);
        return out;
    }

public:
    ProvisionedConfig loadConfig() {
        ProvisionedConfig cfg;
        _prefs.begin("xiaomai", true);
        cfg.ssid = _prefs.getString("ssid", "");
        cfg.pass = _prefs.getString("pass", "");
        cfg.remote = _prefs.getBool("remote", true);
        cfg.remoteHost = _prefs.getString("host", REMOTE_HOST);
        cfg.remotePort = _prefs.getUShort("port", REMOTE_PORT);
        cfg.remoteToken = _prefs.getString("token", REMOTE_TOKEN);
        _prefs.end();

        if (cfg.remoteHost.length() == 0) cfg.remoteHost = REMOTE_HOST;
        if (cfg.remoteToken.length() == 0) cfg.remoteToken = REMOTE_TOKEN;
        cfg.hasWifi = (cfg.ssid.length() > 0);
        return cfg;
    }

    void saveConfig(const ProvisionedConfig& cfg) {
        _prefs.begin("xiaomai", false);
        _prefs.putString("ssid", cfg.ssid);
        _prefs.putString("pass", cfg.pass);
        _prefs.putBool("remote", cfg.remote);
        if (cfg.remoteHost.length() > 0) _prefs.putString("host", cfg.remoteHost);
        if (cfg.remotePort > 0) _prefs.putUShort("port", cfg.remotePort);
        if (cfg.remoteToken.length() > 0) _prefs.putString("token", cfg.remoteToken);
        _prefs.end();
        Serial.printf("[NVS] Saved Wi-Fi '%s' (remote=%d)\n", cfg.ssid.c_str(), cfg.remote ? 1 : 0);
    }

    // Blocks until phone App provisions a working Wi-Fi connection, then cleanly tears down BLE
    ProvisionedConfig runProvisioningLoop(void (*onWaitingTick)() = nullptr) {
        Serial.println("[BLE-PROV] Starting NimBLE Wi-Fi Provisioning (XiaoMai-Setup)...");
        String scanJson = scanNearbyWifiJson();

        NimBLEDevice::init(BLE_PROV_DEVICE_NAME);
        _server = NimBLEDevice::createServer();
        _server->setCallbacks(new ServerCallbacks());

        NimBLEService* service = _server->createService(BLE_PROV_SERVICE_UUID);

        _scanChar = service->createCharacteristic(
            BLE_CHAR_SCAN_UUID,
            NIMBLE_PROPERTY::READ
        );
        _scanChar->setValue(scanJson.c_str());

        _configChar = service->createCharacteristic(
            BLE_CHAR_CONFIG_UUID,
            NIMBLE_PROPERTY::WRITE | NIMBLE_PROPERTY::WRITE_NR
        );
        _configChar->setCallbacks(new ConfigWriteCallback(this));

        _statusChar = service->createCharacteristic(
            BLE_CHAR_STATUS_UUID,
            NIMBLE_PROPERTY::READ | NIMBLE_PROPERTY::NOTIFY
        );

        service->start();
        NimBLEAdvertising* adv = NimBLEDevice::getAdvertising();
        adv->addServiceUUID(BLE_PROV_SERVICE_UUID);
        adv->enableScanResponse(true);
        adv->start();

        notifyStatus("ready");
        Serial.println("[BLE-PROV] Advertising as 'XiaoMai-Setup'. Waiting for mobile app...");

        ProvisionedConfig result = loadConfig();

        while (true) {
            if (onWaitingTick) onWaitingTick();

            if (_pendingConfig) {
                _pendingConfig = false;
                String raw = _rxJson;
                Serial.printf("[BLE-PROV] Received config: %s\n", raw.c_str());

                JsonDocument doc;
                DeserializationError err = deserializeJson(doc, raw);
                if (err || !doc["ssid"].is<const char*>()) {
                    notifyStatus("failed", "reason", "invalid_json");
                    continue;
                }

                String newSsid = doc["ssid"] | "";
                String newPass = doc["pass"] | "";
                newSsid.trim();
                if (newSsid.length() == 0) {
                    notifyStatus("failed", "reason", "empty_ssid");
                    continue;
                }

                bool defaultRemote = (newSsid != WIFI_SSID && newSsid != WIFI_SSID_ALT);
                bool isRemote = doc["remote"].is<bool>() ? doc["remote"].as<bool>() : defaultRemote;

                result.ssid = newSsid;
                result.pass = newPass;
                result.remote = isRemote;
                if (doc["host"].is<const char*>() && strlen(doc["host"] | "") > 0) {
                    result.remoteHost = doc["host"] | "";
                }
                if (doc["port"].is<int>() && doc["port"].as<int>() > 0) {
                    result.remotePort = (uint16_t)doc["port"].as<int>();
                }
                if (doc["token"].is<const char*>() && strlen(doc["token"] | "") > 0) {
                    result.remoteToken = doc["token"] | "";
                }
                result.hasWifi = true;

                notifyStatus("connecting", "ssid", newSsid.c_str());

                WiFi.disconnect(true);
                delay(200);
                WiFi.begin(newSsid.c_str(), newPass.c_str());
                unsigned long t0 = millis();
                while (WiFi.status() != WL_CONNECTED && millis() - t0 < 15000) {
                    if (onWaitingTick) onWaitingTick();
                    delay(250);
                }

                if (WiFi.status() == WL_CONNECTED) {
                    saveConfig(result);
                    String ipStr = WiFi.localIP().toString();
                    notifyStatus("connected", "ip", ipStr.c_str());
                    delay(1200);
                    break;
                } else {
                    WiFi.disconnect(true);
                    notifyStatus("failed", "reason", "wifi_connect_failed");
                }
            }
            delay(50);
        }

        NimBLEDevice::deinit(true);
        _server = nullptr;
        _scanChar = nullptr;
        _configChar = nullptr;
        _statusChar = nullptr;
        Serial.println("[BLE-PROV] NimBLE deinitialized, Wi-Fi ready!");
        return result;
    }
};
