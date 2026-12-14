// SafeGuard APD camera node, firmware 2.x (ESP32-S3-CAM).
//
// The node streams JPEG frames over a WebSocket to the Edge Gateway (STB) and
// follows its commands. All alarm decisions are made by the gateway; the node
// only runs the buzzer relay, the status OLED and the button menu.
//
// Robustness, see docs in RENCANA (plan artifact):
//  - OTA over Wi-Fi (ArduinoOTA, password = node token). A new image stays
//    "pending" until it reaches the gateway; if it does not within 2 min, or
//    crashes first, the bootloader returns to the previous image.
//  - Safe mode after 3 crash/watchdog/brownout resets in a row: Wi-Fi + OTA +
//    OLED only, no camera.
//  - Up to 5 saved Wi-Fi networks, strongest known one is joined; phone setup
//    portal (button menu) adds networks.
//  - Gateway discovery: mDNS service _safeguard._tcp, URL host, last good IP,
//    Wi-Fi gateway IP on STB-CAM. App heartbeat every 5 s; no reply for 15 s
//    = reconnect.
//  - Loop watchdog (30 s), camera re-init when frames stop, reboot when stuck.
//  - 2.1: camera sensor settings from the gateway (OV2640 and OV5640: anti-banding,
//    AE level, gain ceiling, dim mode, white balance, lens correction), the values
//    the sensor really took are reported back ("applied"); alarm commands carry
//    cmd_id/incident/cycle and a repeated or late command never rings twice.
//
// Protocol (JSON text frames; binary frame = 16-byte FRM1 header + JPEG):
//  node -> gw : hello, hb, stats, ack, reported, event
//  gw -> node : welcome, hb_ack, config, desired, alarm, cmd, status, det
//
// Pins: relay GPIO14 (HIGH = on), OLED SSD1306 I2C SDA 41 / SCL 42,
//       button GPIO21 to GND (internal pull-up).
//
// Serial 115200, one command per line:
//   show | status | oled | wifi | wifi del <n> | set ssid|pass|url|token|id <v>
//   alarm | alarm off | portal | reboot | factory | i2c (OLED wiring check, 2.1.2)
#include <Arduino.h>
#include <esp_mac.h>
#include <ArduinoJson.h>
#include <ArduinoOTA.h>
#include <DNSServer.h>
#include <ESPmDNS.h>
#include <Preferences.h>
#include <WebServer.h>
#include <WebSocketsClient.h>
#include <WiFi.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <U8g2_for_Adafruit_GFX.h>
#include <esp_camera.h>
#include <esp_heap_caps.h>
#include <esp_ota_ops.h>
#include <esp_task_wdt.h>
#include <esp_wifi.h>
#include <esp_rom_gpio.h>
#include <driver/gpio.h>
#include <soc/gpio_sig_map.h>

#include "camera_pins.h"
#include "root_ca.h"
#include "bounded_websocket.h"

#if SAFEGUARD_TCP_BUFFER_BYTES == 32768
static const char *FW_VERSION = "2.1.10-tcp32";
#elif SAFEGUARD_TCP_BUFFER_BYTES == 65535
static const char *FW_VERSION = "2.1.10-tcp64";
#else
static const char *FW_VERSION = "2.1.9";
#endif
unsigned actualTcpSendBuffer();
unsigned tcpSendBufferBytes = 0;
static const int PROTO = 2;

#if defined(CAMERA_MODEL_AI_THINKER)
// Free pins on the AI-Thinker ESP32-CAM (no SD card in use). GPIO12 is a strapping pin (flash voltage):
// safe for a button to GND, never for something that pulls it HIGH at boot. GPIO4 = bright flash LED.
static const int RELAY_PIN = 13;
static const int OLED_SDA = 14, OLED_SCL = 15;
static const int BUTTON_PIN = 12;
static const int FLASH_LED_PIN = 4;
#else
static const int RELAY_PIN = 14;
static const int OLED_SDA = 41, OLED_SCL = 42;
static const int BUTTON_PIN = 21;
static const int FLASH_LED_PIN = -1;
#endif

static const uint32_t HB_PERIOD_MS = 5000;        // heartbeat to gateway
static const uint32_t GW_SILENT_MS = 15000;       // no message from a proto-2 gateway -> reconnect
static const uint32_t GW_SILENT_LEGACY_MS = 90000;  // gateway that never sent "welcome"
static const uint32_t GW_DIAL_MS = 12000;         // one discovery candidate
static const uint32_t OTA_CONFIRM_MS = 120000;    // pending image must reach the gateway in time
static const uint32_t BOOT_GOOD_MS = 60000;       // clears the crash counter
static const uint32_t NO_FRAME_REINIT_MS = 60000;
static const uint32_t NO_FRAME_REBOOT_MS = 300000;
static const uint32_t NO_GW_REBOOT_MS = 900000;   // 15 min without the gateway (Wi-Fi up) -> reboot
static const uint32_t LONG_PRESS_MS = 2000, DEBOUNCE_MS = 40, MENU_TIMEOUT_MS = 20000;
static const uint32_t PORTAL_TIMEOUT_MS = 180000;
static const size_t WS_HEADER_ROOM = 14;
static const int MAX_NETS = 5;

struct __attribute__((packed)) FrameHeader {
  char magic[4];
  uint32_t seq;
  uint32_t capture_ms;
  uint16_t width;
  uint16_t height;
};
static_assert(sizeof(FrameHeader) == 16, "must match the gateway");

// ---------------------------------------------------------------- state
struct Net {
  String ssid, pass;
};

// Camera sensor settings (2.1). Names on the wire match SGSM (sgsm/pipeline.py "sensor.*").
enum Banding : uint8_t { BAND_OFF, BAND_50, BAND_60, BAND_AUTO };
const char *const BAND_NAMES[] = {"off", "50", "60", "auto"};
const char *const GAIN_NAMES[] = {"2x", "4x", "8x", "16x", "32x", "64x", "128x", "default"};
const uint8_t GAIN_DEFAULT = 7;  // keep the driver value (OV2640 8x, OV5640 about 15.5x)
const char *const WB_NAMES[] = {"auto", "sunny", "cloudy", "office", "home"};
struct SensorCfg {
  uint8_t banding = BAND_50;  // PLN mains 50 Hz
  int8_t aeLevel = 0;         // -5..5 (OV2640 takes -2..2, clamped when applied)
  uint8_t gain = GAIN_DEFAULT;  // index in GAIN_NAMES
  bool aec2 = false;          // OV2640: DSP AEC; OV5640: night mode
  uint8_t wb = 0;             // index in WB_NAMES
  bool lenc = true;
};

struct NodeCfg {  // per-node settings, set from the gateway/app or the menu
  uint32_t ver = 0;
  bool alarmEnabled = true;
  uint16_t alarmDurS = 12, onMs = 500, offMs = 500;
  uint8_t oledRot = 0, camRot = 0, font = 0;  // rot: 0 or 2 (180 deg); font: 0..4 (FONT_COUNT)
  SensorCfg sensor;
};

// What the sensor really runs (read back after applying), reported to the gateway.
struct SensorApplied {
  bool valid = false;
  int8_t aeLevel = 0;
  int gain = 0;         // OV2640: index, OV5640: raw ceiling in 1/16 steps
  bool aec2 = false, lenc = false;
  uint8_t wb = 0;
  String banding = "-";  // read from the sensor registers
  int bandStep = -1;     // OV2640: lines per 1/100 s (BD50)
  String note;
} applied;
uint32_t XCLK_HZ = 20000000;
const uint16_t ALARM_MIN_MS = 10;  // = alarmTask period

struct Prov {  // provisioning (kept on factory reset)
  String url, token;
} prov;
// A timed transport benchmark is RAM-only. Reboot or expiry restores NVS provisioning.
Prov streamTestOriginal, streamTestTarget;
uint32_t streamTestStartAt = 0, streamTestUntil = 0, streamTestDurationMs = 0;

Preferences prefs;
Net nets[MAX_NETS];
int netCount = 0;
NodeCfg cfg;
String nodeId;
String lastGwIp;

SemaphoreHandle_t lock = nullptr;
struct Lock {
  Lock() { xSemaphoreTake(lock, portMAX_DELAY); }
  ~Lock() { xSemaphoreGive(lock); }
};

// RTC memory survives software resets, crashes and watchdog resets.
RTC_NOINIT_ATTR uint32_t rtcMagic, rtcBadBoots;
bool safeMode = false, otaPending = false, otaConfirmed = false, otaActive = false;
int otaPercent = -1;

// Milliseconds from t to now, 0 when t is newer than now. Stamps are set in
// callbacks and other tasks after a caller read "now"; plain now - t would
// wrap to ~49 days (e.g. a button press closed the menu at once).
static inline uint32_t ago(uint32_t now, uint32_t t) {
  int32_t d = (int32_t)(now - t);
  return d > 0 ? (uint32_t)d : 0;
}
const char *resetReasonText = "?";

// camera
bool cameraReady = false;
String sensorName = "none";
framesize_t frameSize = FRAMESIZE_VGA;
int jpegQuality = 12;
float targetFps = 2.0f;
uint32_t nextFrameAt = 0, seq = 0, lastFrameOkAt = 0, lastCamInitAt = 0;
uint32_t camErrors = 0, camErrStreak = 0, sendErrors = 0, skipped = 0, camReinits = 0;
uint8_t *sendBuf = nullptr;
size_t sendBufSize = 0;
uint8_t cameraBuffers = 2;
bool diagStreamPaused = false, diagCameraOff = false;
bool gateClockDuringSend = false;
uint32_t diagUntil = 0;
uint32_t winCaptureMs = 0, winSendMaxMs = 0;

// gateway link
BoundedWebSocketsClient ws;
String authHeader;
enum GwState : uint8_t { GW_IDLE, GW_DIALING, GW_UP };
volatile GwState gwState = GW_IDLE;
bool gwProto2 = false;  // gateway sent "welcome"
String gwTarget;        // candidate being dialed / connected (for OLED)
int candIndex = 0;
uint32_t dialStartedAt = 0, lastRxAt = 0, lastHbAt = 0, hbSeq = 0, gwUpSince = 0, gwDownSince = 0;
uint32_t gwConnects = 0, lastStatsAt = 0, winSent = 0, winSendMs = 0, winBytes = 0;
float dispFps = 0;
uint32_t dispSendMs = 0, dispAt = 0, dispSent = 0, dispSendSum = 0;

// wifi
volatile uint8_t wifiReason = 0;
uint32_t wifiStartedAt = 0;
bool mdnsUp = false, otaUp = false;

// detection status from the gateway (display only)
struct Det {
  String state = "-";  // ok | offline | delayed | -
  int persons = 0, violations = 0, noHelmet = 0, noVest = 0;
  uint32_t at = 0;
} det;

// alarm (decided by the gateway)
volatile uint32_t alarmStart = 0, alarmUntil = 0;
String alarmIncident, alarmReason, mutedIncident;
uint32_t alarmCount = 0;

// UI
Adafruit_SSD1306 oled(128, 64, &Wire, -1, 400000UL, 400000UL);
U8G2_FOR_ADAFRUIT_GFX u8g;  // text on the SSD1306 buffer with u8g2 fonts
bool oledOk = false;
volatile bool oledDumpRequested = false;
enum UiMode : uint8_t { UI_STATUS, UI_MENU, UI_EDIT, UI_CONFIRM, UI_PORTAL, UI_MSG };
UiMode uiMode = UI_STATUS;
int statusPage = 0, menuIndex = 0;
uint32_t uiActivityAt = 0, msgUntil = 0;
String msgText;
int editValue = 0, confirmChoice = 0;  // confirm: 0 = Batal, 1 = Ya

// actions the UI task asks the main loop to do
enum Action : uint8_t { A_NONE, A_RESTART, A_FACTORY, A_PORTAL, A_SAVE_CFG, A_ID_CHANGED, A_MUTE };
QueueHandle_t actions = nullptr;

// setup portal
WebServer portalServer(80);
DNSServer portalDns;
bool portalActive = false;
uint32_t portalStartedAt = 0, portalActivityAt = 0;
String portalSsid, portalPass;
enum TryState : uint8_t { TRY_NONE, TRY_RUNNING, TRY_OK, TRY_FAIL };
volatile TryState tryState = TRY_NONE;
uint32_t tryStartedAt = 0;
Net tryNet;

// ---------------------------------------------------------------- helpers
void printLine(const String &s) { Serial.print(s + "\n"); }

void event(const char *name, const char *detail = nullptr) {
  JsonDocument d;
  d["event"] = name;
  if (detail) d["detail"] = detail;
  String out;
  serializeJson(d, out);
  printLine(out);
}

void post(Action a) {
  if (actions) xQueueSend(actions, &a, 0);
}

String macStr() { return WiFi.macAddress(); }

String defaultId() {
  // eFuse MAC: WiFi.macAddress() is all zeros before Wi-Fi starts on the plain ESP32 (gave "cam-000000")
  uint8_t mac[6] = {0};
  esp_read_mac(mac, ESP_MAC_WIFI_STA);
  char id[16];
  snprintf(id, sizeof(id), "cam-%02x%02x%02x", mac[3], mac[4], mac[5]);
  return String(id);
}

String displayId() {  // "cam-2" -> "CAM 02"
  if (nodeId.startsWith("cam-") && nodeId.length() <= 6 && isDigit(nodeId[4])) {
    char b[12];
    snprintf(b, sizeof(b), "CAM %02d", nodeId.substring(4).toInt());
    return b;
  }
  String s = nodeId;
  s.toUpperCase();
  return s.substring(0, 8);
}

const char *resetName(esp_reset_reason_t r) {
  switch (r) {
    case ESP_RST_POWERON: return "poweron";
    case ESP_RST_EXT: return "external";
    case ESP_RST_SW: return "software";
    case ESP_RST_PANIC: return "panic";
    case ESP_RST_INT_WDT: return "int_wdt";
    case ESP_RST_TASK_WDT: return "task_wdt";
    case ESP_RST_WDT: return "wdt";
    case ESP_RST_BROWNOUT: return "brownout";
    case ESP_RST_USB: return "usb";
    case ESP_RST_DEEPSLEEP: return "deepsleep";
    default: return "other";
  }
}

String asciiOnly(const String &in) {
  String out;
  for (size_t i = 0; i < in.length(); i++) {
    uint8_t c = in[i];
    if (c == 0xC2 && i + 1 < in.length() && (uint8_t)in[i + 1] == 0xB1) {
      out += '~';
      i++;
    } else if (c >= 32 && c < 127) {
      out += (char)c;
    }
  }
  return out;
}

String clockText(uint32_t s) {
  char b[16];
  if (s >= 3600) snprintf(b, sizeof(b), "%luh%02lu", s / 3600, (s / 60) % 60);
  else snprintf(b, sizeof(b), "%lu:%02lu", s / 60, s % 60);
  return b;
}

const char *frameSizeName(framesize_t f) {
  switch (f) {
    case FRAMESIZE_QVGA: return "QVGA";
    case FRAMESIZE_VGA: return "VGA";
    case FRAMESIZE_SVGA: return "SVGA";
    default: return "?";
  }
}

bool parseFrameSize(const char *name, framesize_t &out) {
  if (!name) return false;
  if (!strcmp(name, "QVGA")) out = FRAMESIZE_QVGA;
  else if (!strcmp(name, "VGA")) out = FRAMESIZE_VGA;
  else if (!strcmp(name, "SVGA")) out = FRAMESIZE_SVGA;
  else return false;
  return true;
}

const char *wifiReasonText(uint8_t r) {
  switch (r) {
    case WIFI_REASON_NO_AP_FOUND: return "SSID tdk ada";
    case WIFI_REASON_AUTH_FAIL:
    case WIFI_REASON_AUTH_EXPIRE:
    case WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT:
    case WIFI_REASON_HANDSHAKE_TIMEOUT: return "password salah?";
    case 210:
    case 211: return "keamanan beda";
    case WIFI_REASON_BEACON_TIMEOUT: return "sinyal hilang";
    default: return nullptr;
  }
}

void onWifiEvent(arduino_event_id_t id, arduino_event_info_t info) {
  if (id == ARDUINO_EVENT_WIFI_STA_DISCONNECTED) wifiReason = info.wifi_sta_disconnected.reason;
  else if (id == ARDUINO_EVENT_WIFI_STA_GOT_IP) wifiReason = 0;
}

struct Endpoint {
  bool ok = false, secure = false;
  String host, path = "/ws/camera";
  uint16_t port = 8081;
};

Endpoint parseUrl(const String &url) {
  Endpoint e;
  String rest;
  if (url.startsWith("wss://")) {
    e.secure = true;
    e.port = 443;
    rest = url.substring(6);
  } else if (url.startsWith("ws://")) {
    e.port = 80;
    rest = url.substring(5);
  } else {
    return e;
  }
  int slash = rest.indexOf('/');
  String hostPort = slash < 0 ? rest : rest.substring(0, slash);
  if (slash >= 0) e.path = rest.substring(slash);
  int colon = hostPort.indexOf(':');
  e.host = colon < 0 ? hostPort : hostPort.substring(0, colon);
  if (colon >= 0) e.port = hostPort.substring(colon + 1).toInt();
  e.ok = e.host.length() > 0 && e.port > 0;
  return e;
}

// ---------------------------------------------------------------- settings
void saveNets() {
  JsonDocument d;
  JsonArray a = d.to<JsonArray>();
  for (int i = 0; i < netCount; i++) {
    JsonObject o = a.add<JsonObject>();
    o["s"] = nets[i].ssid;
    o["p"] = nets[i].pass;
  }
  String out;
  serializeJson(d, out);
  prefs.putString("nets", out);
}

// Adds (or moves) a network to the front of the list.
void addNet(const String &ssid, const String &pass) {
  if (ssid.isEmpty()) return;
  Net n{ssid, pass};
  int found = -1;
  for (int i = 0; i < netCount; i++)
    if (nets[i].ssid == ssid) found = i;
  int last = found >= 0 ? found : min(netCount, MAX_NETS - 1);
  for (int i = last; i > 0; i--) nets[i] = nets[i - 1];
  nets[0] = n;
  if (found < 0 && netCount < MAX_NETS) netCount++;
  saveNets();
}

void delNet(int idx) {
  if (idx < 0 || idx >= netCount) return;
  for (int i = idx; i < netCount - 1; i++) nets[i] = nets[i + 1];
  netCount--;
  saveNets();
}

void saveCfg() {
  JsonDocument d;
  d["ver"] = cfg.ver;
  d["al"] = cfg.alarmEnabled;
  d["dur"] = cfg.alarmDurS;
  d["on"] = cfg.onMs;
  d["off"] = cfg.offMs;
  d["orot"] = cfg.oledRot;
  d["crot"] = cfg.camRot;
  d["font"] = cfg.font;
  d["sb"] = cfg.sensor.banding;
  d["sae"] = cfg.sensor.aeLevel;
  d["sg"] = cfg.sensor.gain;
  d["sa2"] = cfg.sensor.aec2;
  d["swb"] = cfg.sensor.wb;
  d["sl"] = cfg.sensor.lenc;
  String out;
  serializeJson(d, out);
  prefs.putString("cfg", out);
}

// Validates and applies one settings object (from the gateway or loaded).
// Returns false with err set when a value is out of range.
bool applyCfgJson(JsonVariantConst o, NodeCfg &c, String &err) {
  NodeCfg n = c;
  JsonVariantConst al = o["alarm"];
  if (!al.isNull()) {
    if (!al["enabled"].isNull()) n.alarmEnabled = al["enabled"].as<bool>();
    if (!al["dur_s"].isNull()) n.alarmDurS = al["dur_s"].as<int>();
    if (!al["on_ms"].isNull()) n.onMs = al["on_ms"].as<int>();
    if (!al["off_ms"].isNull()) n.offMs = al["off_ms"].as<int>();
  }
  if (!o["oled"]["rot"].isNull()) n.oledRot = o["oled"]["rot"].as<int>() ? 2 : 0;
  if (!o["oled"]["font"].isNull()) {
    int f = o["oled"]["font"].as<int>();
    if (f < 0 || f > 4) err = "font 0..4";
    else n.font = f;
  }
  if (!o["cam"]["rot"].isNull()) n.camRot = o["cam"]["rot"].as<int>() ? 2 : 0;
  JsonVariantConst se = o["sensor"];
  if (!se.isNull()) {
    auto pick = [&](const char *key, const char *const *names, int count, uint8_t &out) {
      if (se[key].isNull()) return;
      String v = se[key].as<String>();
      for (int i = 0; i < count; i++)
        if (v == names[i]) {
          out = i;
          return;
        }
      err = String(key) + " tidak dikenal";
    };
    pick("banding", BAND_NAMES, 4, n.sensor.banding);
    pick("gainceiling", GAIN_NAMES, 8, n.sensor.gain);
    pick("wb_mode", WB_NAMES, 5, n.sensor.wb);
    if (!se["ae_level"].isNull()) {
      int v = se["ae_level"].as<int>();
      if (v < -5 || v > 5) err = "ae_level -5..5";
      else n.sensor.aeLevel = v;
    }
    if (!se["aec2"].isNull()) n.sensor.aec2 = se["aec2"].as<bool>();
    if (!se["lenc"].isNull()) n.sensor.lenc = se["lenc"].as<bool>();
  }
  if (err.length()) return false;
  if (n.alarmDurS < 1 || n.alarmDurS > 120) err = "dur_s 1..120";
  // 2.1.1: down to 10 ms (alarmTask runs every 10 ms). A mechanical relay may not follow below ~20 ms.
  else if (n.onMs < ALARM_MIN_MS || n.onMs > 3000) err = "on_ms 10..3000";
  else if (n.offMs > 3000 || (n.offMs > 0 && n.offMs < ALARM_MIN_MS)) err = "off_ms 0 atau 10..3000";
  if (err.length()) return false;
  c = n;
  return true;
}

void loadSettings() {
  prov.url = prefs.getString("url", "");
  prov.token = prefs.getString("token", "");
  nodeId = prefs.getString("id", "");
  if (nodeId.isEmpty()) nodeId = defaultId();
  lastGwIp = prefs.getString("gwip", "");
  netCount = 0;
  JsonDocument d;
  if (!deserializeJson(d, prefs.getString("nets", "[]"))) {
    for (JsonObjectConst o : d.as<JsonArrayConst>()) {
      if (netCount >= MAX_NETS) break;
      nets[netCount++] = Net{String(o["s"] | ""), String(o["p"] | "")};
    }
  }
  // firmware 1.x kept one network under "ssid"/"pass": migrate it once
  String oldSsid = prefs.getString("ssid", "");
  if (oldSsid.length()) {
    String oldPass = prefs.getString("pass", "");
    bool known = false;
    for (int i = 0; i < netCount; i++) known |= nets[i].ssid == oldSsid;
    if (!known) addNet(oldSsid, oldPass);
    prefs.remove("ssid");
    prefs.remove("pass");
  }
  JsonDocument c;
  if (!deserializeJson(c, prefs.getString("cfg", "{}"))) {
    cfg.ver = c["ver"] | 0;
    cfg.alarmEnabled = c["al"] | true;
    cfg.alarmDurS = c["dur"] | 12;
    cfg.onMs = c["on"] | 500;
    cfg.offMs = c["off"] | 500;
    cfg.oledRot = c["orot"] | 0;
    cfg.camRot = c["crot"] | 0;
    cfg.font = min(4, (int)(c["font"] | 0));
    cfg.sensor.banding = min(3, (int)(c["sb"] | (int)BAND_50));
    cfg.sensor.aeLevel = constrain((int)(c["sae"] | 0), -5, 5);
    cfg.sensor.gain = min((int)GAIN_DEFAULT, (int)(c["sg"] | (int)GAIN_DEFAULT));
    cfg.sensor.aec2 = c["sa2"] | false;
    cfg.sensor.wb = min(4, (int)(c["swb"] | 0));
    cfg.sensor.lenc = c["sl"] | true;
  }
}

void factoryReset() {
  // provisioning (url, token) is kept so the node can still reach the gateway
  String url = prov.url, token = prov.token;
  prefs.clear();
  prefs.putString("url", url);
  prefs.putString("token", token);
  event("factory");
}

void printSettings() {
  JsonDocument d;
  d["event"] = "settings";
  d["id"] = nodeId;
  d["mac"] = macStr();
  JsonArray a = d["wifi"].to<JsonArray>();
  for (int i = 0; i < netCount; i++) a.add(nets[i].ssid);
  d["url"] = prov.url;
  d["token_set"] = prov.token.length() > 0;
  d["fw"] = FW_VERSION;
  d["board"] = BOARD_NAME;
  d["tcp_send_buffer"] = tcpSendBufferBytes;
  d["safe_mode"] = safeMode;
  d["cfg_ver"] = cfg.ver;
  String out;
  serializeJson(d, out);
  printLine(out);
}

// ---------------------------------------------------------------- camera
void applySensor(sensor_t *s);
void cameraClockOutput(bool enabled);

int cameraXclkDrive() {
#if CONFIG_IDF_TARGET_ESP32S3
  gpio_drive_cap_t actual;
  if (gpio_get_drive_capability((gpio_num_t)XCLK_GPIO_NUM, &actual) == ESP_OK) return (int)actual;
#endif
  return -1;
}

bool initCamera() {
  camera_config_t c = {};
  c.ledc_channel = LEDC_CHANNEL_0;
  c.ledc_timer = LEDC_TIMER_0;
  c.pin_d0 = Y2_GPIO_NUM;
  c.pin_d1 = Y3_GPIO_NUM;
  c.pin_d2 = Y4_GPIO_NUM;
  c.pin_d3 = Y5_GPIO_NUM;
  c.pin_d4 = Y6_GPIO_NUM;
  c.pin_d5 = Y7_GPIO_NUM;
  c.pin_d6 = Y8_GPIO_NUM;
  c.pin_d7 = Y9_GPIO_NUM;
  c.pin_xclk = XCLK_GPIO_NUM;
  c.pin_pclk = PCLK_GPIO_NUM;
  c.pin_vsync = VSYNC_GPIO_NUM;
  c.pin_href = HREF_GPIO_NUM;
  c.pin_sccb_sda = SIOD_GPIO_NUM;
  c.pin_sccb_scl = SIOC_GPIO_NUM;
  c.pin_pwdn = PWDN_GPIO_NUM;
  c.pin_reset = RESET_GPIO_NUM;
  c.xclk_freq_hz = XCLK_HZ;
  c.pixel_format = PIXFORMAT_JPEG;
  bool psram = psramFound();
  c.frame_size = psram ? FRAMESIZE_SVGA : FRAMESIZE_QVGA;
  c.jpeg_quality = jpegQuality;
  c.fb_count = psram ? cameraBuffers : 1;
  c.fb_location = psram ? CAMERA_FB_IN_PSRAM : CAMERA_FB_IN_DRAM;
  c.grab_mode = cameraBuffers > 1 ? CAMERA_GRAB_LATEST : CAMERA_GRAB_WHEN_EMPTY;
  lastCamInitAt = millis();
  esp_err_t err = esp_camera_init(&c);
  if (err != ESP_OK) {
    char detail[40];
    snprintf(detail, sizeof(detail), "esp_camera_init 0x%x", err);
    event("camera_error", detail);
    Lock l;
    sensorName = "error";
    return false;
  }
#if CONFIG_IDF_TARGET_ESP32S3
  // Reduce XCLK edge drive without changing its 20 MHz frequency. Reapply on
  // every init/reinit: the camera driver configures the pad during startup.
  err = gpio_set_drive_capability((gpio_num_t)XCLK_GPIO_NUM, GPIO_DRIVE_CAP_0);
  if (err != ESP_OK || cameraXclkDrive() != (int)GPIO_DRIVE_CAP_0) {
    event("camera_error", "XCLK drive setup failed");
    esp_camera_deinit();
    cameraClockOutput(false);
    return false;
  }
#endif
  sensor_t *s = esp_camera_sensor_get();
  camera_sensor_info_t *info = esp_camera_sensor_get_info(&s->id);
  {
    Lock l;
    sensorName = info ? String(info->name) : "PID 0x" + String(s->id.PID, HEX);
  }
  if (!psram) frameSize = FRAMESIZE_QVGA;
  s->set_framesize(s, frameSize);
  s->set_quality(s, jpegQuality);
  s->set_vflip(s, cfg.camRot ? 1 : 0);
  s->set_hmirror(s, cfg.camRot ? 1 : 0);
  lastFrameOkAt = millis();
  camErrStreak = 0;
  event("camera_ready", sensorName.c_str());
  applySensor(s);
  return true;
}

// Keep the sensor's DVP bus quiet while Wi-Fi is transmitting a JPEG. Unlike
// full deinit this preserves exposure and the capture driver's buffers.
void cameraClockOutput(bool enabled) {
#if CONFIG_IDF_TARGET_ESP32S3
  esp_rom_gpio_connect_out_signal(XCLK_GPIO_NUM, enabled ? CAM_CLK_IDX : SIG_GPIO_OUT_IDX, false, false);
  if (!enabled) gpio_set_level((gpio_num_t)XCLK_GPIO_NUM, 0);
#endif
}

// ---------------------------------------------------------------- sensor settings (2.1)
// OV2640 banding: COM8 (sensor bank 0x13) bit5 = filter on, COM3 (0x0C) bits 2..1 = 50 Hz (0x04),
// 60 Hz (0x00) or auto (0x02). The driver's band step tables (BD50 0x4F / BD60 0x50 = 0xCA / 0xA8 for
// CIF and SVGA modes) are computed for a 24 MHz XCLK; the step is "sensor lines in 1/100 s", which
// scales with XCLK, so it is rewritten for the 20 MHz used here. Sensor-bank registers are 0x1xx in
// set_reg (bit 8 selects the bank). The mode tables rewrite BD50/BD60 on a frame-size change, so this
// runs again after set_framesize.
// OV5640 banding (same as the Linux ov5640 driver): 0x3C01 bit7 = manual (1) / auto detect (0),
// 0x3C00 bit2 = 50 Hz (1) / 60 Hz (0), 0x3A00 bit5 = band filter on. The esp32-camera default is
// already manual 50 Hz; the band step there comes from the driver's own PLL setup and is kept.
// OV5640 set_gainceiling writes the raw ceiling (1/16 steps, 10 bits), not the 2x..128x index.
static int ov5640GainRaw(int index) { return min(1023, 32 << index); }  // 2x=32 .. 64x=1023 (max)

void applySensor(sensor_t *s) {
  if (!s) return;
  const SensorCfg &c = cfg.sensor;
  SensorApplied a;
  int pid = s->id.PID;
  int failed = 0;
  auto chk = [&](int r) { if (r != 0) failed++; };
  if (pid == OV2640_PID) {
    int level = constrain((int)c.aeLevel, -2, 2);
    if (level != c.aeLevel) a.note = "ae_level dibatasi -2..2 (OV2640)";
    chk(s->set_ae_level(s, level));
    chk(s->set_gainceiling(s, (gainceiling_t)(c.gain == GAIN_DEFAULT ? GAINCEILING_8X : c.gain)));  // driver default 8x
    chk(s->set_aec2(s, c.aec2));
    chk(s->set_whitebal(s, 1));
    chk(s->set_wb_mode(s, c.wb));
    chk(s->set_lenc(s, c.lenc));
    chk(s->set_reg(s, 0x113, 0x20, c.banding == BAND_OFF ? 0x00 : 0x20));
    if (c.banding != BAND_OFF) {
      int com3 = c.banding == BAND_50 ? 0x04 : c.banding == BAND_60 ? 0x00 : 0x02;
      chk(s->set_reg(s, 0x10C, 0x06, com3));
      if (frameSize <= FRAMESIZE_SVGA) {  // CIF / SVGA sensor modes (UXGA uses other steps)
        int bd50 = (0xCA * (int)(XCLK_HZ / 100000) + 120) / 240;  // 0xCA at 24 MHz -> 168 at 20 MHz
        int bd60 = (0xA8 * (int)(XCLK_HZ / 100000) + 120) / 240;
        chk(s->set_reg(s, 0x14F, 0xFF, bd50));
        chk(s->set_reg(s, 0x150, 0xFF, bd60));
      }
    }
    int com8 = s->get_reg(s, 0x113, 0xFF), com3 = s->get_reg(s, 0x10C, 0xFF);
    a.bandStep = s->get_reg(s, 0x14F, 0xFF);
    a.banding = com8 < 0 || com3 < 0 ? "?" : !(com8 & 0x20) ? "off" : (com3 & 0x02) ? "auto" : (com3 & 0x04) ? "50" : "60";
  } else if (pid == OV5640_PID) {
    chk(s->set_ae_level(s, c.aeLevel));
    if (c.gain == 6) a.note = "OV5640: penguatan maksimal 64x";
    chk(s->set_gainceiling(s, (gainceiling_t)(c.gain == GAIN_DEFAULT ? 0xF8 : ov5640GainRaw(c.gain))));  // 0xF8 = driver default
    chk(s->set_aec2(s, c.aec2));
    chk(s->set_whitebal(s, 1));
    chk(s->set_wb_mode(s, c.wb));
    chk(s->set_lenc(s, c.lenc));
    chk(s->set_reg(s, 0x3A00, 0x20, c.banding == BAND_OFF ? 0x00 : 0x20));
    chk(s->set_reg(s, 0x3C01, 0x80, c.banding == BAND_AUTO ? 0x00 : 0x80));
    chk(s->set_reg(s, 0x3C00, 0x04, c.banding == BAND_60 ? 0x00 : 0x04));
    int en = s->get_reg(s, 0x3A00, 0xFF), man = s->get_reg(s, 0x3C01, 0xFF), sel = s->get_reg(s, 0x3C00, 0xFF);
    a.banding = en < 0 || man < 0 || sel < 0 ? "?" : !(en & 0x20) ? "off" : !(man & 0x80) ? "auto" : (sel & 0x04) ? "50" : "60";
  } else {
    a.note = "sensor tidak dikenal: setelan tidak dipakai";
    applied = a;
    return;
  }
  a.valid = true;
  a.aeLevel = s->status.ae_level;
  a.gain = s->status.gainceiling;
  a.aec2 = s->status.aec2;
  a.wb = s->status.wb_mode;
  a.lenc = s->status.lenc;
  if (failed) a.note += String(a.note.length() ? "; " : "") + String(failed) + " register gagal ditulis";
  applied = a;
  char detail[80];
  snprintf(detail, sizeof(detail), "band %s ae %d gain %d wb %d%s", a.banding.c_str(), a.aeLevel, a.gain, a.wb,
           failed ? " (ada gagal)" : "");
  event("sensor_applied", detail);
}

void fillApplied(JsonObject o) {
  o["sensor"] = sensorName;
  if (!applied.valid) {
    o["note"] = applied.note.length() ? applied.note : "kamera belum siap";
    return;
  }
  o["banding"] = applied.banding;
  o["ae_level"] = applied.aeLevel;
  if (sensorName == "OV2640") o["gainceiling"] = GAIN_NAMES[min(6, max(0, applied.gain))];
  else o["gainceiling_raw"] = applied.gain;  // OV5640: 1/16 steps (16 = 1x)
  o["aec2"] = applied.aec2;
  o["wb_mode"] = WB_NAMES[min(4, (int)applied.wb)];
  o["lenc"] = applied.lenc;
  if (applied.bandStep >= 0) o["band_step"] = applied.bandStep;
  if (applied.note.length()) o["note"] = applied.note;
}

void reinitCamera(const char *why) {
  event("camera_reinit", why);
  camReinits++;
  esp_camera_deinit();
  cameraClockOutput(false);
  delay(50);
  cameraReady = initCamera();
}

void applyCamRotation() {
  if (!cameraReady) return;
  sensor_t *s = esp_camera_sensor_get();
  s->set_vflip(s, cfg.camRot ? 1 : 0);
  s->set_hmirror(s, cfg.camRot ? 1 : 0);
}

void applyCameraSettings(framesize_t size, int quality) {
  if (!cameraReady) {
    frameSize = size;
    jpegQuality = quality;
    return;
  }
  sensor_t *s = esp_camera_sensor_get();
  if (size != frameSize && (psramFound() || size == FRAMESIZE_QVGA))
    if (s->set_framesize(s, size) == 0) {
      frameSize = size;
      applySensor(s);  // the mode tables reset the band step
    }
  if (quality != jpegQuality && s->set_quality(s, quality) == 0) jpegQuality = quality;
}

// ---------------------------------------------------------------- alarm
bool alarmActive(uint32_t now) { return alarmUntil && (int32_t)(alarmUntil - now) > 0; }

// Last 8 incidents and the highest buzzer cycle rung for each: a resent or late "start" with
// a cycle that already rang is a duplicate (2.1). Kept in RAM; the gateway engine keeps its own count.
struct IncMem {
  String id;
  uint8_t cycle = 0;
} incMem[8];
uint8_t incMemNext = 0;
String lastAlarmCmd;

IncMem *incFind(const String &id) {
  for (auto &m : incMem)
    if (m.id.length() && m.id == id) return &m;
  return nullptr;
}

void incRecord(const String &id, int cycle) {
  if (!id.length()) return;
  IncMem *m = incFind(id);
  if (!m) {
    m = &incMem[incMemNext];
    incMemNext = (incMemNext + 1) % 8;
    m->id = id;
    m->cycle = 0;
  }
  if (cycle > m->cycle) m->cycle = min(cycle, 255);
}

// Returns what happened: started | already_active | muted | disabled | duplicate
const char *startAlarm(const String &incident, const String &reason, int cycle = 0, const char *cmdId = "") {
  uint32_t now = millis();
  if (!cfg.alarmEnabled) {
    event("alarm_ignored", "alarm disabled in settings");
    return "disabled";
  }
  if (incident.length() && incident == mutedIncident) return "muted";
  if (cycle > 0 && incident.length()) {
    IncMem *m = incFind(incident);
    if (m && cycle <= m->cycle) {
      event("alarm_duplicate", incident.c_str());
      return "duplicate";
    }
  }
  if (alarmActive(now) && incident == alarmIncident) {
    incRecord(incident, cycle);
    return "already_active";
  }
  {
    Lock l;
    alarmIncident = incident;
    alarmReason = asciiOnly(reason);
    if (cmdId && *cmdId) lastAlarmCmd = cmdId;
  }
  incRecord(incident, cycle);
  alarmStart = now;
  alarmUntil = now + (uint32_t)cfg.alarmDurS * 1000;
  alarmCount++;
  event("alarm", reason.c_str());
  return "started";
}

void stopAlarm(const char *why) {
  if (!alarmUntil) return;
  alarmUntil = 0;
  digitalWrite(RELAY_PIN, LOW);
  event("alarm_stop", why);
}

void alarmTask(void *) {
  int level = LOW;
  for (;;) {
    uint32_t now = millis();
    int want = LOW;
    if (alarmActive(now)) {
      uint32_t period = cfg.onMs + cfg.offMs;
      want = (cfg.offMs == 0 || ((ago(now, alarmStart)) % period) < cfg.onMs) ? HIGH : LOW;
    } else if (alarmUntil) {
      alarmUntil = 0;
      event("alarm_end");
    }
    if (want != level) {
      level = want;
      digitalWrite(RELAY_PIN, level);
    }
    vTaskDelay(pdMS_TO_TICKS(10));
  }
}

// ---------------------------------------------------------------- gateway link
void sendJson(JsonDocument &d) {
  if (gwState != GW_UP) return;
  String out;
  serializeJson(d, out);
  ws.sendTXT(out);
}

void sendAck(const char *id, bool ok, const char *err = nullptr, const char *result = nullptr) {
  if (!id || !*id) return;
  JsonDocument d;
  d["type"] = "ack";
  d["id"] = id;
  d["ok"] = ok;
  if (err) d["err"] = err;
  if (result) d["result"] = result;
  sendJson(d);
}

void fillCfg(JsonObject o) {
  JsonObject al = o["alarm"].to<JsonObject>();
  al["enabled"] = cfg.alarmEnabled;
  al["dur_s"] = cfg.alarmDurS;
  al["on_ms"] = cfg.onMs;
  al["off_ms"] = cfg.offMs;
  o["oled"]["rot"] = cfg.oledRot ? 1 : 0;
  o["oled"]["font"] = cfg.font;
  o["cam"]["rot"] = cfg.camRot ? 1 : 0;
  JsonObject se = o["sensor"].to<JsonObject>();
  se["banding"] = BAND_NAMES[cfg.sensor.banding];
  se["ae_level"] = cfg.sensor.aeLevel;
  se["gainceiling"] = GAIN_NAMES[cfg.sensor.gain];
  se["aec2"] = cfg.sensor.aec2;
  se["wb_mode"] = WB_NAMES[cfg.sensor.wb];
  se["lenc"] = cfg.sensor.lenc;
}

void sendReported(const char *source) {
  JsonDocument d;
  d["type"] = "reported";
  d["ver"] = cfg.ver;
  d["source"] = source;
  d["id"] = nodeId;
  fillCfg(d["cfg"].to<JsonObject>());
  fillApplied(d["applied"].to<JsonObject>());
  sendJson(d);
}

void sendHello() {
  JsonDocument d;
  d["type"] = "hello";
  d["proto"] = PROTO;
  d["tcp_send_buffer"] = tcpSendBufferBytes;
  d["id"] = nodeId;
  d["mac"] = macStr();
  d["fw"] = FW_VERSION;
  d["board"] = BOARD_NAME;
  {
    Lock l;
    d["sensor"] = sensorName;
  }
  d["psram"] = ESP.getPsramSize();
  d["framesize"] = frameSizeName(frameSize);
  d["xclk_drive"] = cameraXclkDrive();
  d["quality"] = jpegQuality;
  d["cfg_ver"] = cfg.ver;
  d["reset_reason"] = resetReasonText;
  d["bad_boots"] = rtcBadBoots;
  d["safe_mode"] = safeMode;
  d["ota_pending"] = otaPending && !otaConfirmed;
  fillCfg(d["cfg"].to<JsonObject>());
  fillApplied(d["applied"].to<JsonObject>());
  sendJson(d);
}

void sendHb(uint32_t now) {
  JsonDocument d;
  d["type"] = "hb";
  d["tcp_send_buffer"] = tcpSendBufferBytes;
  d["seq"] = ++hbSeq;
  d["up"] = now / 1000;
  d["heap"] = ESP.getFreeHeap();
  d["psram_free"] = ESP.getFreePsram();
  d["rssi"] = WiFi.RSSI();
  d["ch"] = WiFi.channel();
  d["ip"] = WiFi.localIP().toString();
  d["ssid"] = WiFi.SSID();
  d["last_frame_ms"] = lastFrameOkAt ? (long)ago(now, lastFrameOkAt) : -1L;
  d["cam_ok"] = cameraReady;
  d["alarm"] = alarmActive(now);
  d["muted"] = mutedIncident.length() > 0;
  sendJson(d);
}

void sendStats(uint32_t now) {
  float span = (ago(now, lastStatsAt)) / 1000.0f;
  JsonDocument d;
  d["type"] = "stats";
  d["tcp_send_buffer"] = tcpSendBufferBytes;
  d["fps"] = roundf(10.0f * winSent / span) / 10.0f;
  d["send_ms"] = winSent ? winSendMs / winSent : 0;
  d["send_max_ms"] = winSendMaxMs;
  d["capture_ms"] = winSent ? winCaptureMs / winSent : 0;
  d["write_timeouts"] = ws.writeTimeouts;
  d["diag_paused"] = diagStreamPaused;
  d["diag_camera_off"] = diagCameraOff;
  d["clock_gated_send"] = gateClockDuringSend;
  d["xclk_hz"] = XCLK_HZ;
  d["xclk_drive"] = cameraXclkDrive();
  d["camera_buffers"] = cameraBuffers;
  int8_t txPower = 0;
  esp_wifi_get_max_tx_power(&txPower);
  d["tx_power_qdbm"] = txPower;
  wifi_ps_type_t ps;
  uint8_t protocol = 0;
  esp_wifi_get_ps(&ps);
  esp_wifi_get_protocol(WIFI_IF_STA, &protocol);
  d["wifi_ps"] = (int)ps;
  d["wifi_protocol"] = protocol;
  d["kb"] = winSent ? roundf(10.0f * winBytes / winSent / 1024.0f) / 10.0f : 0;
  d["target_fps"] = targetFps;
  d["rssi"] = WiFi.RSSI();
  d["channel"] = WiFi.channel();
  d["bssid"] = WiFi.BSSIDstr();
  d["ip"] = WiFi.localIP().toString();
  d["fw"] = FW_VERSION;
  d["heap"] = ESP.getFreeHeap();
  d["psram_free"] = ESP.getFreePsram();
  d["skipped"] = skipped;
  d["cam_errors"] = camErrors;
  d["cam_reinits"] = camReinits;
  d["send_errors"] = sendErrors;
  d["connects"] = gwConnects;
  d["uptime_s"] = now / 1000;
  d["event"] = "stream_stats";
  {
    String out;
    serializeJson(d, out);
    printLine(out);
  }
  sendJson(d);
  winSent = winSendMs = winBytes = winCaptureMs = winSendMaxMs = 0;
  lastStatsAt = now;
}

void confirmOta(const char *why) {
  if (!otaPending || otaConfirmed) return;
  if (esp_ota_mark_app_valid_cancel_rollback() == ESP_OK) {
    otaConfirmed = true;
    event("ota_confirmed", why);
    JsonDocument d;
    d["type"] = "event";
    d["event"] = "ota_confirmed";
    d["fw"] = FW_VERSION;
    d["why"] = why;
    sendJson(d);
  }
}

void handleDesired(JsonDocument &d) {
  const char *id = d["id"] | "";
  uint32_t ver = d["ver"] | 0;
  String err;
  NodeCfg n = cfg;
  if (!applyCfgJson(d["cfg"], n, err)) {
    sendAck(id, false, err.c_str());
    return;
  }
  bool camChanged = n.camRot != cfg.camRot;
  bool oledChanged = n.oledRot != cfg.oledRot;
  bool sensorChanged = memcmp(&n.sensor, &cfg.sensor, sizeof(SensorCfg)) != 0;
  n.ver = ver;
  {
    Lock l;
    cfg = n;
  }
  saveCfg();
  if (camChanged) applyCamRotation();
  if (sensorChanged && cameraReady) applySensor(esp_camera_sensor_get());
  if (oledChanged && oledOk) oled.setRotation(cfg.oledRot);
  String newId = d["cfg"]["id"] | "";
  sendAck(id, true);
  sendReported("gateway");
  event("desired_applied", String(ver).c_str());
  if (newId.length() && newId != nodeId && newId.length() <= 16) {
    prefs.putString("id", newId);
    {
      Lock l;
      nodeId = newId;
    }
    post(A_ID_CHANGED);
  }
}

void handleServerText(uint8_t *payload, size_t length) {
  lastRxAt = millis();
  JsonDocument d;
  if (deserializeJson(d, payload, length)) return;
  const char *type = d["type"] | "";
  if (!strcmp(type, "hb_ack")) return;
  if (!strcmp(type, "welcome")) {
    gwProto2 = true;
    confirmOta("gateway welcome");
    return;
  }
  if (!strcmp(type, "config")) {
    float fps = constrain((float)(d["fps"] | targetFps), 0.2f, 30.0f);
    if (fabsf(fps - targetFps) > 0.01f) {
      targetFps = fps;
      nextFrameAt = millis();
    }
    framesize_t size = frameSize;
    parseFrameSize(d["framesize"] | "", size);
    applyCameraSettings(size, constrain((int)(d["quality"] | jpegQuality), 6, 40));
    char detail[48];
    snprintf(detail, sizeof(detail), "fps %.1f %s q%d", targetFps, frameSizeName(frameSize), jpegQuality);
    event("config", detail);
    return;
  }
  if (!strcmp(type, "desired")) return handleDesired(d);
  if (!strcmp(type, "alarm")) {
    const char *action = d["action"] | "";
    const char *id = d["id"] | "";
    String incident = d["incident"] | "";
    if (!strcmp(action, "start")) {
      const char *result = startAlarm(incident, String(d["reason"] | "pelanggaran APD"), d["cycle"] | 0, id);
      sendAck(id, true, nullptr, result);
    } else if (!strcmp(action, "stop")) {
      if (!incident.length() || incident == alarmIncident) stopAlarm("gateway");
      if (incident == mutedIncident) mutedIncident = "";
      sendAck(id, true);
    } else if (!strcmp(action, "mute")) {
      mutedIncident = alarmIncident;
      stopAlarm("mute (app)");
      sendAck(id, true);
    } else {
      sendAck(id, false, "unknown action");
    }
    return;
  }
  if (!strcmp(type, "cmd")) {
    const char *action = d["action"] | "";
    const char *id = d["id"] | "";
    if (!strcmp(action, "stream_test")) {
      String url = d["url"] | "", token = d["token"] | "";
      int seconds = d["seconds"] | 180;
      Endpoint target = parseUrl(url);
      if (streamTestStartAt || streamTestUntil || !target.ok || !target.secure ||
          target.path != "/ws/camera" || token.length() < 16 || token.length() > 256 || seconds < 30 || seconds > 600) {
        sendAck(id, false, "invalid or active stream test");
      } else {
        streamTestTarget = {url, token};
        streamTestDurationMs = (uint32_t)seconds * 1000;
        streamTestStartAt = millis() + 500;
        sendAck(id, true);
        event("stream_test_scheduled");
      }
    } else if (!strcmp(action, "restart")) {
      sendAck(id, true);
      post(A_RESTART);
    } else {
      sendAck(id, false, "unknown cmd");
    }
    return;
  }
  if (!strcmp(type, "status") || !strcmp(type, "det")) {  // display only
    Lock l;
    det.state = String(d["detect"] | "ok");
    det.persons = d["persons"] | 0;
    det.violations = d["violations"] | 0;
    det.noHelmet = (d["no_helmet"] | 0) + (d["no_apd"] | 0);
    det.noVest = (d["no_vest"] | 0) + (d["no_apd"] | 0);
    det.at = millis();
  }
}

void onWebSocket(WStype_t type, uint8_t *payload, size_t length) {
  switch (type) {
    case WStype_CONNECTED: {
      uint32_t now = millis();
      gwState = GW_UP;
      gwProto2 = false;
      gwConnects++;
      gwUpSince = lastRxAt = lastHbAt = lastStatsAt = nextFrameAt = now;
      winSent = winSendMs = winBytes = winCaptureMs = winSendMaxMs = 0;
      if (gwTarget != lastGwIp && gwTarget.length() && isDigit(gwTarget[0])) {
        lastGwIp = gwTarget;
        prefs.putString("gwip", lastGwIp);
      }
      sendHello();
      event("gateway_connected", gwTarget.c_str());
      break;
    }
    case WStype_DISCONNECTED:
      if (gwState == GW_UP) {
        event("gateway_disconnected");
        gwDownSince = millis();
        dialStartedAt = millis();  // first retry the known IP; avoid a new mDNS query on every stall
      }
      if (gwState == GW_UP) gwState = GW_DIALING;
      {
        Lock l;
        det.state = "-";
      }
      break;
    case WStype_TEXT:
      handleServerText(payload, length);
      break;
    case WStype_BIN:
    case WStype_PONG:
    case WStype_PING:
      lastRxAt = millis();
      break;
    default:
      break;
  }
}

// Resolves discovery candidate i to host/port; returns false when there is none.
bool candidate(int i, String &host, uint16_t &port, bool &secure, String &path) {
  Endpoint e = parseUrl(prov.url);
  secure = e.secure;
  path = e.ok ? e.path : "/ws/camera";
  port = e.ok ? e.port : 8081;
  switch (i) {
    case 0: {  // mDNS service advertised by the gateway (local gateways only)
      if (secure || !mdnsUp) return false;
      int n = MDNS.queryService("safeguard", "tcp");
      if (n <= 0) return false;
      host = MDNS.address(0).toString();
      port = MDNS.port(0);
      return host != "0.0.0.0";
    }
    case 1:  // host from the provisioned URL
      if (!e.ok) return false;
      host = e.host;
      if (!secure && host.endsWith(".local") && mdnsUp) {
        IPAddress ip = MDNS.queryHost(host.substring(0, host.length() - 6), 2000);
        if (ip != IPAddress()) host = ip.toString();
      }
      return true;
    case 2:  // last gateway IP that worked
      if (secure || lastGwIp.isEmpty()) return false;
      host = lastGwIp;
      return true;
    case 3:  // on the STB's own access point the gateway is the router
      if (secure || WiFi.SSID() != "STB-CAM") return false;
      host = WiFi.gatewayIP().toString();
      return true;
    default:
      return false;
  }
}

void dialNext() {
  if (prov.token.isEmpty() || prov.url.isEmpty()) return;
  String host, path;
  uint16_t port;
  bool secure;
  for (int tries = 0; tries < 4; tries++) {
    int i = candIndex;
    candIndex = (candIndex + 1) % 4;
    if (!candidate(i, host, port, secure, path)) continue;
    ws.disconnect();
    authHeader = "Authorization: Bearer " + prov.token + "\r\nX-Node-Mac: " + macStr();
    ws.setExtraHeaders(authHeader.c_str());
    ws.onEvent(onWebSocket);
    ws.setReconnectInterval(2000);
    ws.disableHeartbeat();  // app-level heartbeat instead
    if (secure) ws.beginSslWithCA(host.c_str(), port, path.c_str(), ROOT_CA_BUNDLE, "arduino");
    else ws.begin(host.c_str(), port, path.c_str(), "arduino");
    gwTarget = host;
    gwState = GW_DIALING;
    dialStartedAt = millis();
    char detail[64];
    snprintf(detail, sizeof(detail), "#%d %s:%u", i, host.c_str(), port);
    event("gateway_dialing", detail);
    return;
  }
}

void serviceGateway(uint32_t now) {
  if (WiFi.status() != WL_CONNECTED) {
    if (gwState != GW_IDLE) {
      ws.disconnect();
      gwState = GW_IDLE;
      gwDownSince = now;
    }
    return;
  }
  if (gwState == GW_IDLE) {
    candIndex = 0;
    dialNext();
    return;
  }
  ws.loop();
  now = millis();  // ws.loop() may have stamped lastRxAt / gwUpSince after the old "now"
  if (gwState == GW_DIALING && ago(now, dialStartedAt) > GW_DIAL_MS) dialNext();
  if (gwState == GW_UP) {
    uint32_t silent = gwProto2 ? GW_SILENT_MS : GW_SILENT_LEGACY_MS;
    if (ago(now, lastRxAt) > silent) {
      event("gateway_silent", "reconnecting");
      gwDownSince = now;
      candIndex = 0;
      dialNext();
      return;
    }
    if (ago(now, lastHbAt) >= HB_PERIOD_MS) {
      lastHbAt = now;
      sendHb(now);
    }
    if (ago(now, lastStatsAt) >= 2000) sendStats(now);
    if (ago(now, gwUpSince) > 30000) confirmOta("30 s connected");
  }
}

// ---------------------------------------------------------------- streaming
void sendFrame() {
  uint32_t captureStarted = millis();
  camera_fb_t *fb = esp_camera_fb_get();
  if (fb) {
    uint32_t captured = (uint32_t)((uint64_t)fb->timestamp.tv_sec * 1000 + fb->timestamp.tv_usec / 1000);
    if (captured && ago(millis(), captured) > 250) {
      // With one buffer the driver waits when it fills. After a network stall,
      // discard that waiting image and capture a fresh observation.
      esp_camera_fb_return(fb);
      skipped++;
      fb = esp_camera_fb_get();
    }
  }
  if (!fb) {
    camErrors++;
    camErrStreak++;
    return;
  }
  if (fb->format != PIXFORMAT_JPEG || fb->len < 4) {
    esp_camera_fb_return(fb);
    camErrors++;
    camErrStreak++;
    return;
  }
  camErrStreak = 0;
  size_t total = sizeof(FrameHeader) + fb->len;
  if (WS_HEADER_ROOM + total > sendBufSize) {
    size_t want = WS_HEADER_ROOM + total + 16384;
    uint8_t *grown = (uint8_t *)heap_caps_realloc(sendBuf, want, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!grown) grown = (uint8_t *)realloc(sendBuf, want);
    if (!grown) {
      esp_camera_fb_return(fb);
      camErrors++;
      return;
    }
    sendBuf = grown;
    sendBufSize = want;
  }
  FrameHeader h;
  memcpy(h.magic, "FRM1", 4);
  h.seq = seq++;
  h.capture_ms = (uint32_t)((uint64_t)fb->timestamp.tv_sec * 1000 + fb->timestamp.tv_usec / 1000);
  if (!h.capture_ms) h.capture_ms = millis();
  h.width = fb->width;
  h.height = fb->height;
  uint8_t *payload = sendBuf + WS_HEADER_ROOM;
  memcpy(payload, &h, sizeof(h));
  memcpy(payload + sizeof(h), fb->buf, fb->len);
  esp_camera_fb_return(fb);
  uint32_t captureTook = millis() - captureStarted;
  uint32_t started = millis();
  if (gateClockDuringSend) cameraClockOutput(false);
  bool ok = ws.sendBIN(sendBuf, total, true);
  if (gateClockDuringSend) cameraClockOutput(true);
  uint32_t took = millis() - started;
  winSendMaxMs = max(winSendMaxMs, took);
  if (ok) {
    lastFrameOkAt = millis();
    winSent++;
    winSendMs += took;
    winCaptureMs += captureTook;
    winBytes += total - sizeof(h);
    dispSent++;
    dispSendSum += took;
  } else {
    sendErrors++;
    // Continuing after a partial write would corrupt the WebSocket stream.
    ws.disconnect();
  }
}

void serviceStream(uint32_t now) {
  if (gwState != GW_UP || !cameraReady || diagStreamPaused || portalActive || otaActive) return;
  if ((int32_t)(now - nextFrameAt) < 0) return;
  uint32_t interval = (uint32_t)(1000.0f / targetFps);
  sendFrame();
  nextFrameAt += interval;
  now = millis();
  if ((int32_t)(now - nextFrameAt) > (int32_t)interval) {
    uint32_t missed = (now - nextFrameAt) / interval;
    skipped += missed;
    nextFrameAt += missed * interval;
  }
}

// Detects a node that is connected but no longer doing its job.
void serviceHealth(uint32_t now) {
  if (!safeMode && rtcBadBoots && now > BOOT_GOOD_MS) {
    rtcBadBoots = 0;
    event("boot_good");
  }
  if (otaPending && !otaConfirmed && now > OTA_CONFIRM_MS) {
    event("ota_rollback", "gateway not reached in time");
    delay(100);
    esp_ota_mark_app_invalid_rollback_and_reboot();
  }
  if (safeMode || portalActive || otaActive) return;
  if (diagUntil) {
    if ((int32_t)(now - diagUntil) < 0) return;
    diagUntil = 0;
    if (diagCameraOff) {
      diagCameraOff = false;
      cameraReady = initCamera();
    }
    diagStreamPaused = false;
    lastFrameOkAt = nextFrameAt = millis();
    event("diag", "expired; normal streaming restored");
  }
  if (!cameraReady && ago(now, lastCamInitAt) > 10000) reinitCamera("init failed earlier");
  if (cameraReady && camErrStreak >= 10) reinitCamera("10 failed captures");
  bool shouldStream = gwState == GW_UP && cameraReady;
  if (shouldStream && ago(now, gwUpSince) > 10000) {
    uint32_t idle = ago(now, lastFrameOkAt);
    if (idle > NO_FRAME_REBOOT_MS) {
      event("reboot", "no frame sent for 5 min");
      delay(100);
      ESP.restart();
    }
    if (idle > NO_FRAME_REINIT_MS && ago(now, lastCamInitAt) > NO_FRAME_REINIT_MS) reinitCamera("no frame sent for 60 s");
  }
  if (WiFi.status() == WL_CONNECTED && gwState != GW_UP && gwDownSince && ago(now, gwDownSince) > NO_GW_REBOOT_MS) {
    event("reboot", "gateway unreachable for 15 min");
    delay(100);
    ESP.restart();
  }
}

// ---------------------------------------------------------------- wifi
void startWifi() {
  if (netCount == 0) return;
  int best = -1, bestRssi = -1000;
  int n = WiFi.scanNetworks(false, false, false, 120);
  for (int k = 0; k < n; k++) {
    for (int i = 0; i < netCount; i++) {
      if (WiFi.SSID(k) == nets[i].ssid && WiFi.RSSI(k) > bestRssi) {
        best = i;
        bestRssi = WiFi.RSSI(k);
      }
    }
  }
  WiFi.scanDelete();
  if (best < 0) best = 0;  // none seen: try the most recent anyway (hidden SSID, scan miss)
  WiFi.disconnect();
  WiFi.begin(nets[best].ssid.c_str(), nets[best].pass.c_str());
  wifiStartedAt = millis();
  char detail[64];
  snprintf(detail, sizeof(detail), "%s (%d dBm, %d tersimpan)", nets[best].ssid.c_str(), bestRssi, netCount);
  event("wifi_connecting", detail);
}

void serviceWifi(uint32_t now) {
  if (portalActive && tryState == TRY_RUNNING) return;  // the portal owns the station while testing
  if (WiFi.status() == WL_CONNECTED) {
    if (!tcpSendBufferBytes) {
      tcpSendBufferBytes = actualTcpSendBuffer();
      event("tcp_send_buffer", String(tcpSendBufferBytes).c_str());
    }
    if (!mdnsUp) {
      mdnsUp = MDNS.begin(nodeId.c_str());
      char detail[96];
      snprintf(detail, sizeof(detail), "%s ip %s ch %d rssi %d", WiFi.SSID().c_str(), WiFi.localIP().toString().c_str(),
               WiFi.channel(), WiFi.RSSI());
      event("wifi_connected", detail);
    }
    if (!otaUp && prov.token.length()) {
      ArduinoOTA.setHostname(nodeId.c_str());
      ArduinoOTA.setPassword(prov.token.c_str());
      ArduinoOTA.setMdnsEnabled(false);  // MDNS already started above
      ArduinoOTA.onStart([]() {
        otaActive = true;
        otaPercent = 0;
        disableLoopWDT();
        stopAlarm("ota");
        event("ota_start");
      });
      ArduinoOTA.onProgress([](unsigned int done, unsigned int total) { otaPercent = total ? done * 100 / total : 0; });
      ArduinoOTA.onEnd([]() { event("ota_end"); });
      ArduinoOTA.onError([](ota_error_t e) {
        otaActive = false;
        otaPercent = -1;
        enableLoopWDT();
        event("ota_error", String((int)e).c_str());
      });
      ArduinoOTA.begin();
      otaUp = true;
    }
    return;
  }
  if (mdnsUp) {
    MDNS.end();
    mdnsUp = false;
  }
  if (netCount && (wifiStartedAt == 0 || ago(now, wifiStartedAt) > 20000)) startWifi();
}

// ---------------------------------------------------------------- setup portal
String htmlEscape(const String &s) {
  String o;
  for (char c : s) {
    if (c == '<') o += "&lt;";
    else if (c == '>') o += "&gt;";
    else if (c == '&') o += "&amp;";
    else if (c == '"') o += "&quot;";
    else o += c;
  }
  return o;
}

void portalPage() {
  portalActivityAt = millis();
  String opts;
  int n = WiFi.scanComplete();
  if (n == WIFI_SCAN_FAILED) WiFi.scanNetworks(true);
  for (int i = 0; i < n && i < 20; i++)
    opts += "<option value=\"" + htmlEscape(WiFi.SSID(i)) + "\">" + htmlEscape(WiFi.SSID(i)) + " (" + WiFi.RSSI(i) +
            " dBm)</option>";
  String saved;
  for (int i = 0; i < netCount; i++) saved += "<li>" + htmlEscape(nets[i].ssid) + "</li>";
  String page =
      "<!doctype html><meta name=viewport content='width=device-width'><title>" + nodeId +
      "</title><style>body{font-family:sans-serif;max-width:420px;margin:20px auto;padding:0 12px}"
      "input,select,button{width:100%;padding:10px;margin:6px 0;font-size:16px}</style>"
      "<h2>" + htmlEscape(nodeId) + " &mdash; pilih Wi-Fi</h2>"
      "<form method=post action=/save><select name=ssid>" + opts +
      "</select><input name=manual placeholder='atau ketik SSID'><input name=pass type=password "
      "placeholder='password (kosong = terbuka)'><button>Simpan &amp; coba</button></form>"
      "<p><a href=/>pindai ulang</a></p><h3>Tersimpan</h3><ul>" + saved +
      "</ul><p>Wi-Fi lama tidak dihapus sampai yang baru berhasil.</p>";
  if (n >= 0) {
    WiFi.scanDelete();
    WiFi.scanNetworks(true);  // refresh in the background for the next view
  }
  portalServer.send(200, "text/html", page);
}

void portalSave() {
  portalActivityAt = millis();
  String ssid = portalServer.arg("manual");
  if (ssid.isEmpty()) ssid = portalServer.arg("ssid");
  if (ssid.isEmpty() || ssid.length() > 32 || portalServer.arg("pass").length() > 64) {
    portalServer.send(400, "text/plain", "SSID kosong / terlalu panjang");
    return;
  }
  tryNet = Net{ssid, portalServer.arg("pass")};
  tryState = TRY_RUNNING;
  tryStartedAt = millis();
  WiFi.disconnect();
  WiFi.begin(tryNet.ssid.c_str(), tryNet.pass.c_str());
  portalServer.send(200, "text/html",
                    "<meta http-equiv=refresh content='3;url=/result'><p>Mencoba " + htmlEscape(ssid) + "...</p>");
}

void portalResult() {
  portalActivityAt = millis();
  String msg = tryState == TRY_RUNNING ? "Masih mencoba..." : tryState == TRY_OK ? "BERHASIL. Node kembali normal."
                                                                                    : "GAGAL. Cek password, lalu coba lagi.";
  String refresh = tryState == TRY_RUNNING ? "<meta http-equiv=refresh content='3'>" : "";
  portalServer.send(200, "text/html", refresh + "<p>" + msg + "</p><p><a href=/>kembali</a></p>");
}

void startPortal() {
  if (portalActive) return;
  char apName[24], apPass[12];
  String m = macStr();
  m.replace(":", "");
  snprintf(apName, sizeof(apName), "CAM-SETUP-%s", m.substring(8).c_str());
  snprintf(apPass, sizeof(apPass), "%08lu", (unsigned long)(esp_random() % 100000000UL));
  portalSsid = apName;
  portalPass = apPass;
  stopAlarm("portal");
  WiFi.mode(WIFI_AP_STA);
  WiFi.softAP(apName, apPass);
  portalDns.start(53, "*", WiFi.softAPIP());
  portalServer.on("/", HTTP_GET, portalPage);
  portalServer.on("/save", HTTP_POST, portalSave);
  portalServer.on("/result", HTTP_GET, portalResult);
  portalServer.onNotFound([]() {
    portalServer.sendHeader("Location", "http://192.168.4.1/");
    portalServer.send(302, "text/plain", "");
  });
  portalServer.begin();
  WiFi.scanNetworks(true);
  portalActive = true;
  tryState = TRY_NONE;
  portalStartedAt = portalActivityAt = millis();
  uiMode = UI_PORTAL;
  event("portal_start", apName);
}

void stopPortal(const char *why) {
  if (!portalActive) return;
  portalServer.stop();
  portalDns.stop();
  WiFi.softAPdisconnect(true);
  WiFi.mode(WIFI_STA);
  portalActive = false;
  uiMode = UI_STATUS;
  wifiStartedAt = 0;  // reconnect with the saved list right away
  event("portal_stop", why);
}

void servicePortal(uint32_t now) {
  if (!portalActive) return;
  portalDns.processNextRequest();
  portalServer.handleClient();
  if (tryState == TRY_RUNNING) {
    if (WiFi.status() == WL_CONNECTED && WiFi.SSID() == tryNet.ssid) {
      addNet(tryNet.ssid, tryNet.pass);
      tryState = TRY_OK;
      event("portal_wifi_ok", tryNet.ssid.c_str());
      msgText = "WiFi tersimpan:\n" + asciiOnly(tryNet.ssid);
      msgUntil = now + 4000;
    } else if (ago(now, tryStartedAt) > 20000) {
      tryState = TRY_FAIL;
      event("portal_wifi_fail", tryNet.ssid.c_str());
      wifiStartedAt = 0;  // back to the saved networks
    }
  }
  if (tryState == TRY_OK && ago(now, portalActivityAt) > 5000) stopPortal("wifi saved");
  if (ago(now, portalActivityAt) > PORTAL_TIMEOUT_MS) stopPortal("timeout");
}

// ---------------------------------------------------------------- UI: button + menu
enum MenuItem : uint8_t { M_WIFI, M_OLED_ROT, M_CAM_ROT, M_FONT, M_ID, M_RESTART, M_FACTORY, M_EXIT, M_COUNT };
const char *menuNames[M_COUNT] = {"Ganti WiFi", "Rotasi OLED", "Rotasi kamera", "Ukuran huruf",
                                  "ID kamera",  "Restart",     "Factory reset", "Keluar"};
NodeCfg editBefore;

void showMsg(const String &text, uint32_t ms = 1500) {
  msgText = text;
  msgUntil = millis() + ms;
}

int idNumber() { return nodeId.startsWith("cam-") ? nodeId.substring(4).toInt() : 0; }

void onShortPress() {
  uint32_t now = millis();
  uiActivityAt = now;
  if (alarmActive(now)) {  // highest priority: mute
    mutedIncident = alarmIncident;
    stopAlarm("mute (tombol)");
    post(A_MUTE);
    showMsg("ALARM DIBISUKAN\ndeteksi tetap jalan", 2500);
    return;
  }
  switch (uiMode) {
    case UI_STATUS: statusPage = (statusPage + 1) % 3; break;
    case UI_MENU: menuIndex = (menuIndex + 1) % M_COUNT; break;
    case UI_EDIT:
      if (menuIndex == M_ID) editValue = editValue % 9 + 1;
      else if (menuIndex == M_FONT) editValue = (editValue + 1) % 5;
      else editValue = !editValue;
      if (menuIndex == M_OLED_ROT && oledOk) oled.setRotation(editValue ? 2 : 0);  // live preview
      if (menuIndex == M_FONT) cfg.font = editValue;                               // live preview
      break;
    case UI_CONFIRM: confirmChoice = !confirmChoice; break;
    case UI_PORTAL: break;
    default: break;
  }
}

void onLongPress() {
  uint32_t now = millis();
  uiActivityAt = now;
  switch (uiMode) {
    case UI_STATUS:
      uiMode = UI_MENU;
      menuIndex = 0;
      break;
    case UI_MENU:
      switch (menuIndex) {
        case M_WIFI: post(A_PORTAL); break;
        case M_OLED_ROT: editBefore = cfg; editValue = cfg.oledRot ? 1 : 0; uiMode = UI_EDIT; break;
        case M_CAM_ROT: editBefore = cfg; editValue = cfg.camRot ? 1 : 0; uiMode = UI_EDIT; break;
        case M_FONT: editBefore = cfg; editValue = cfg.font; uiMode = UI_EDIT; break;
        case M_ID: editValue = max(1, idNumber()); uiMode = UI_EDIT; break;
        case M_RESTART:
        case M_FACTORY: confirmChoice = 0; uiMode = UI_CONFIRM; break;
        case M_EXIT: uiMode = UI_STATUS; break;
      }
      break;
    case UI_EDIT: {
      if (menuIndex == M_ID) {
        String newId = "cam-" + String(editValue);
        if (newId != nodeId) {
          prefs.putString("id", newId);
          {
            Lock l;
            nodeId = newId;
          }
          post(A_ID_CHANGED);
        }
      } else {
        Lock l;
        if (menuIndex == M_OLED_ROT) cfg.oledRot = editValue ? 2 : 0;
        if (menuIndex == M_CAM_ROT) cfg.camRot = editValue ? 2 : 0;
        if (menuIndex == M_FONT) cfg.font = editValue;
        cfg.ver++;  // local change: the gateway adopts the reported value
      }
      if (menuIndex != M_ID) post(A_SAVE_CFG);
      showMsg("TERSIMPAN");
      uiMode = UI_MENU;
      break;
    }
    case UI_CONFIRM:
      if (confirmChoice) post(menuIndex == M_RESTART ? A_RESTART : A_FACTORY);
      else showMsg("DIBATALKAN");
      uiMode = UI_MENU;
      break;
    case UI_PORTAL: post(A_PORTAL); break;  // hold again = leave the portal
    default: break;
  }
}

void serviceButton() {
  static bool stable = HIGH, lastRaw = HIGH, longFired = false;
  static uint32_t rawAt = 0, downAt = 0;
  bool raw = digitalRead(BUTTON_PIN);
  uint32_t now = millis();
  if (raw != lastRaw) {
    lastRaw = raw;
    rawAt = now;
  }
  if (ago(now, rawAt) >= DEBOUNCE_MS && raw != stable) {
    stable = raw;
    if (stable == LOW) {
      downAt = now;
      longFired = false;
    } else if (!longFired) {
      char detail[24];
      snprintf(detail, sizeof(detail), "short %lu ms", (unsigned long)(ago(now, downAt)));
      event("button", detail);  // also shows false presses (e.g. noise from the relay)
      onShortPress();
    }
  }
  if (stable == LOW && !longFired && ago(now, downAt) >= LONG_PRESS_MS) {
    longFired = true;  // one action per hold; release before the next
    onLongPress();
  }
  // menu timeout: leave without saving, undo a live preview
  if ((uiMode == UI_MENU || uiMode == UI_EDIT || uiMode == UI_CONFIRM) && ago(now, uiActivityAt) > MENU_TIMEOUT_MS) {
    if (uiMode == UI_EDIT) {
      Lock l;
      cfg.font = editBefore.font;
      if (oledOk) oled.setRotation(cfg.oledRot);
    }
    uiMode = UI_STATUS;
  }
}

// ---------------------------------------------------------------- OLED
// Screens fill lines[]: line 0 is the header, the rest the body (empty lines
// are skipped). drawOled() fits that to the chosen font size: the header
// stays on top, a body taller than the display steps through line by line
// (scroll bar on the right) and a line wider than the display slides
// sideways (marquee). So every font size shows the same information.
struct OledFont {
  const uint8_t *font;
  uint8_t h;  // row height in px
  const char *name;
};
const OledFont FONTS[] = {
    {u8g2_font_5x7_tf, 8, "kecil"},          // 8 rows x 25 chars
    {u8g2_font_6x10_tf, 10, "kecil sedang"},  // 6 x 21
    {u8g2_font_7x13_tf, 16, "sedang"},        // 4 x 18
    {u8g2_font_9x15_tf, 16, "sedang besar"},  // 4 x 14
    {u8g2_font_10x20_tf, 21, "besar"},        // 3 x 12
};
const int FONT_COUNT = sizeof(FONTS) / sizeof(FONTS[0]);
const char *fontName(int f) { return FONTS[constrain(f, 0, FONT_COUNT - 1)].name; }

static const int MAX_LINES = 12;
String lines[MAX_LINES];
bool inv[MAX_LINES];
int focusLine = -1;   // body line to keep visible (menu cursor); -1 = auto scroll
int footerLine = -1;  // line pinned to the bottom when there is room (key hints)
String screenKey;     // changes when the screen changes: scrolling restarts

void setLine(int i, bool invert, const char *fmt, ...) {
  if (i < 0 || i >= MAX_LINES) return;
  char b[64];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(b, sizeof(b), fmt, ap);
  va_end(ap);
  lines[i] = b;
  inv[i] = invert;
}

// scroll state (UI task only)
int winStart = 0;
uint32_t winSince = 0, screenSince = 0;  // header slides on its own clock
String lastKey;
bool animating = false;  // something moves: draw more often
static const uint32_t MQ_PAUSE_MS = 1200, MQ_PX_PER_S = 30, STEP_MS = 2500, TOP_HOLD_MS = 4000;

uint32_t marqueeMs(int overflow) { return overflow <= 0 ? 0 : 2 * MQ_PAUSE_MS + overflow * 1000 / MQ_PX_PER_S; }

int marqueeOffset(int overflow, uint32_t t) {
  if (overflow <= 0) return 0;
  uint32_t cycle = marqueeMs(overflow);
  t %= cycle;
  if (t < MQ_PAUSE_MS) return 0;
  t -= MQ_PAUSE_MS;
  return min(overflow, (int)(t * MQ_PX_PER_S / 1000));
}

void drawRow(const String &text, bool invert, int y, int h, int width, uint32_t t) {
  int overflow = u8g.getUTF8Width(text.c_str()) + 1 - width;
  if (overflow > 0) animating = true;
  if (invert) oled.fillRect(0, y, width, h, SSD1306_WHITE);
  u8g.setForegroundColor(invert ? SSD1306_BLACK : SSD1306_WHITE);
  u8g.setBackgroundColor(invert ? SSD1306_WHITE : SSD1306_BLACK);
  int asc = u8g.getFontAscent(), desc = u8g.getFontDescent();  // desc <= 0
  u8g.setCursor(1 - marqueeOffset(overflow, t), y + (h - (asc - desc)) / 2 + asc);  // baseline, centred in the row
  u8g.print(text.c_str());
  if (overflow > 0) oled.fillRect(width, y, 128 - width, h, SSD1306_BLACK);  // clip the slid text
}

void drawOled(uint32_t now) {
  if (!oledOk) return;
  const OledFont &f = FONTS[constrain((int)cfg.font, 0, FONT_COUNT - 1)];
  u8g.setFont(f.font);
  u8g.setFontMode(1);
  int rows = max(2, 64 / f.h);
  // body = non-empty lines after the header, footer apart
  // the footer gets its own row from 4 rows up; on 3 rows it joins the body
  bool footer = footerLine > 0 && lines[footerLine].length() && rows >= 4;
  int body[MAX_LINES], n = 0, focus = -1;
  for (int i = 1; i < MAX_LINES; i++) {
    if ((footer && i == footerLine) || lines[i].isEmpty()) continue;
    if (i == focusLine) focus = n;
    body[n++] = i;
  }
  int vis = rows - 1 - (footer ? 1 : 0);
  bool scroll = n > vis;
  if (screenKey != lastKey) {
    lastKey = screenKey;
    winStart = 0;
    winSince = screenSince = now;
  }
  int width = scroll ? 125 : 128;
  if (!scroll) {
    winStart = 0;
  } else if (focus >= 0) {
    int want = constrain(focus - (vis - 1) / 2, 0, n - vis);
    if (want != winStart) {
      winStart = want;
      winSince = now;
    }
  } else {
    // dwell long enough to read the window, incl. one marquee pass of its lines
    uint32_t dwell = winStart == 0 ? TOP_HOLD_MS : STEP_MS;
    for (int k = 0; k < vis && winStart + k < n; k++)
      dwell = max(dwell, marqueeMs(u8g.getUTF8Width(lines[body[winStart + k]].c_str()) + 1 - width));
    if (ago(now, winSince) >= dwell) {
      winStart = winStart + 1 > n - vis ? 0 : winStart + 1;
      winSince = now;
    }
    winStart = constrain(winStart, 0, n - vis);
  }
  animating = scroll && focus < 0;  // drawRow() also sets it for sliding lines
  uint32_t t = ago(now, winSince);
  oled.clearDisplay();
  drawRow(lines[0], inv[0], 0, f.h, 128, ago(now, screenSince));
  for (int k = 0; k < vis && winStart + k < n; k++) {
    int i = body[winStart + k];
    drawRow(lines[i], inv[i], f.h * (k + 1), f.h, width, t);
  }
  if (footer) drawRow(lines[footerLine], inv[footerLine], 64 - f.h, f.h, width, t);
  if (scroll) {  // scroll bar: where the window is in the body
    int top = f.h, track = (footer ? 64 - f.h : 64) - top;
    int thumb = max(4, track * vis / n);
    int y = top + (track - thumb) * winStart / max(1, n - vis);
    oled.drawFastVLine(126, top, track, SSD1306_WHITE);
    oled.fillRect(125, y, 3, thumb, SSD1306_WHITE);
  }
  oled.display();
}

void printOled() {
  JsonDocument d;
  d["event"] = "oled";
  d["present"] = oledOk;
  d["font"] = fontName(cfg.font);
  JsonArray a = d["lines"].to<JsonArray>();
  for (int i = 0; i < MAX_LINES; i++)
    if (i == 0 || lines[i].length()) a.add(inv[i] ? "[" + lines[i] + "]" : lines[i]);
  d["win"] = winStart;
  String out;
  serializeJson(d, out);
  printLine(out);
}

const char *gwText(uint32_t now) {
  if (WiFi.status() != WL_CONNECTED) return "-";
  if (gwState == GW_UP) return "OK";
  return "OFFLINE";
}

void buildStatus(uint32_t now) {
  for (int i = 0; i < MAX_LINES; i++) setLine(i, false, "");
  focusLine = footerLine = -1;
  bool msgOn = msgUntil && now < msgUntil;
  screenKey = String(uiMode) + "/" + statusPage + "/" + (msgOn ? 1 : 0) + "/" + (alarmActive(now) ? 1 : 0) + "/" +
              cfg.font + "/" + (otaActive ? 1 : 0);
  if (dispAt == 0 || ago(now, dispAt) >= 2000) {
    dispFps = dispAt ? dispSent * 1000.0f / (ago(now, dispAt)) : 0;
    dispSendMs = dispSent ? dispSendSum / dispSent : 0;
    dispSent = dispSendSum = 0;
    dispAt = now;
  }
  bool wifiUp = WiFi.status() == WL_CONNECTED;
  bool alarm = alarmActive(now);
  String id, sensor, reason, detState;
  int persons, viol, noH, noV;
  bool detFresh;
  {
    Lock l;
    id = displayId();
    sensor = sensorName;
    reason = alarmReason;
    detState = det.state;
    persons = det.persons;
    viol = det.violations;
    noH = det.noHelmet;
    noV = det.noVest;
    detFresh = det.at && ago(now, det.at) < 6000;
  }
  if (otaActive) {
    setLine(0, true, "%s UPDATE", id.c_str());
    setLine(2, false, "OTA %d%%", otaPercent);
    setLine(4, false, "jangan cabut daya");
    return;
  }
  if (msgUntil && now < msgUntil) {
    setLine(0, true, "%s", id.c_str());
    int nl = msgText.indexOf('\n');
    setLine(3, false, "%s", (nl < 0 ? msgText : msgText.substring(0, nl)).c_str());
    if (nl >= 0) setLine(4, false, "%s", msgText.substring(nl + 1).c_str());
    return;
  }
  if (uiMode == UI_PORTAL) {
    setLine(0, true, "SETUP WIFI");
    setLine(1, false, "1. HP konek WiFi:");
    setLine(2, false, " %s", portalSsid.c_str());
    setLine(3, false, " pw %s", portalPass.c_str());
    setLine(4, false, "2. buka 192.168.4.1");
    setLine(5, tryState == TRY_FAIL, "%s", tryState == TRY_RUNNING ? "mencoba..." : tryState == TRY_FAIL ? "GAGAL, ulangi"
                                                                               : tryState == TRY_OK ? "BERHASIL" : "");
    setLine(6, false, "sisa %lus", (PORTAL_TIMEOUT_MS - min(PORTAL_TIMEOUT_MS, ago(now, portalActivityAt))) / 1000);
    setLine(7, false, "tahan 2s: keluar");
    return;
  }
  if (uiMode == UI_MENU) {
    setLine(0, true, "MENU %d/%d", menuIndex + 1, (int)M_COUNT);
    for (int k = 0; k < M_COUNT; k++) setLine(1 + k, k == menuIndex, "%s%s", k == menuIndex ? ">" : " ", menuNames[k]);
    focusLine = 1 + menuIndex;
    footerLine = MAX_LINES - 1;
    setLine(footerLine, false, "klik:turun  tahan:OK");
    return;
  }
  if (uiMode == UI_EDIT) {
    setLine(0, true, "%s", menuNames[menuIndex]);
    if (menuIndex == M_ID) setLine(3, false, "  cam-%d  (CAM %02d)", editValue, editValue);
    else if (menuIndex == M_FONT) setLine(3, false, "%d/5 %s", editValue + 1, fontName(editValue));
    else setLine(3, false, "  %s", editValue ? "180 derajat" : "0 derajat");
    focusLine = 3;  // the value never scrolls away
    footerLine = 7;
    setLine(7, false, "klik:ganti tahan:simpan");
    return;
  }
  if (uiMode == UI_CONFIRM) {
    setLine(0, true, "%s?", menuNames[menuIndex]);
    if (menuIndex == M_FACTORY) setLine(2, false, "hapus WiFi, ID, setelan");
    setLine(4, !confirmChoice, " BATAL");
    setLine(5, confirmChoice, " YA");
    focusLine = confirmChoice ? 5 : 4;
    footerLine = 7;
    setLine(7, false, "klik:ganti  tahan:OK");
    return;
  }
  // ---- status pages
  const char *wifiTxt = wifiUp ? "OK" : netCount == 0 ? "belum diatur" : "mencari";
  if (alarm) {
    setLine(0, true, "%s  ALARM %lus", id.c_str(), (alarmUntil - now + 999) / 1000);
    setLine(2, true, " PELANGGARAN APD!");
    setLine(3, false, "%s", reason.c_str());
    if (detFresh) setLine(4, false, "helm-%d rompi-%d", noH, noV);
    setLine(6, true, "  KLIK UNTUK MUTE");
    setLine(7, false, "deteksi tetap jalan");
    return;
  }
  if (statusPage == 0) {
    setLine(0, true, "%s v%s %s", id.c_str(), FW_VERSION, clockText(now / 1000).c_str());
    if (safeMode) setLine(1, true, "SAFE MODE (crash %lu)", rtcBadBoots);
    else {
      const char *why = wifiReasonText(wifiReason);
      setLine(1, !wifiUp, "WiFi  : %s", wifiUp ? "OK" : (why ? why : wifiTxt));
    }
    setLine(2, gwState != GW_UP && wifiUp, "Gatewy: %s", gwText(now));
    setLine(3, !cameraReady && !safeMode, "Kamera: %s", safeMode ? "mati" : cameraReady ? (gwState == GW_UP ? "STREAM" : "siap")
                                                                                      : "ERROR");
    if (gwState != GW_UP) setLine(4, false, "Deteksi: -");
    else if (!detFresh || detState == "offline") setLine(4, detState == "offline", "Deteksi: %s", detState == "offline" ? "OFFLINE" : "tunggu");
    else if (viol) setLine(4, true, "APD: LANGGAR %d/%d", viol, persons);
    else setLine(4, false, "APD: %s", persons ? "OK" : "tdk ada orang");
    setLine(5, false, "Alarm : %s", !cfg.alarmEnabled ? "NONAKTIF" : mutedIncident.length() ? "dibisukan" : "siaga");
    setLine(6, false, "kirim %.1ffps %lums", dispFps, dispSendMs);
    setLine(7, false, "klik:hal  tahan:menu");
  } else if (statusPage == 1) {
    setLine(0, true, "JARINGAN        2/3");
    setLine(1, false, "SSID %s", wifiUp ? WiFi.SSID().c_str() : "-");
    setLine(2, false, "IP %s", wifiUp ? WiFi.localIP().toString().c_str() : "-");
    setLine(3, false, "RSSI %d ch%d", wifiUp ? WiFi.RSSI() : 0, wifiUp ? WiFi.channel() : 0);
    setLine(4, false, "GW %s", gwTarget.length() ? gwTarget.c_str() : "-");
    setLine(5, false, "konek %lu  %s", gwConnects, gwProto2 ? "v2" : gwState == GW_UP ? "v1" : "");
    setLine(6, false, "WiFi tersimpan %d", netCount);
    setLine(7, false, "klik: halaman");
  } else {
    setLine(0, true, "INFO            3/3");
    setLine(1, false, "fw %s%s", FW_VERSION, otaPending && !otaConfirmed ? " BARU" : "");
    setLine(2, false, "reset %s", resetReasonText);
    setLine(3, false, "sensor %s", sensor.c_str());
    setLine(4, false, "%s q%d tgt%.0f", frameSizeName(frameSize), jpegQuality, targetFps);
    setLine(5, sendErrors || camErrors, "err kirim%lu cam%lu", sendErrors, camErrors);
    setLine(6, false, "alarm %us %u/%ums", cfg.alarmDurS, cfg.onMs, cfg.offMs);
    setLine(7, false, "heap %luK", ESP.getFreeHeap() / 1024);
  }
}

void initOled() {
  Wire.begin(OLED_SDA, OLED_SCL, 400000);
  for (uint8_t addr : {0x3C, 0x3D}) {
    Wire.beginTransmission(addr);
    if (Wire.endTransmission() == 0 && oled.begin(SSD1306_SWITCHCAPVCC, addr, true, false)) {
      oledOk = true;
      break;
    }
  }
  event(oledOk ? "oled_ready" : "oled_missing");
  if (oledOk) {
    oled.setRotation(cfg.oledRot);
    u8g.begin(oled);
  }
}

// Serial "i2c": why is the OLED missing? Line levels of SDA/SCL (an I2C module pulls both HIGH
// through its resistors when it has power), every address that answers on SDA 41 / SCL 42 and on the
// swapped pair, then a new OLED start so a fixed cable works without a reboot.
void i2cDiag() {
  JsonDocument d;
  d["event"] = "i2c";
  if (oledOk) {  // the UI task is drawing on the bus: do not touch it
    d["oled"] = "sudah jalan";
    serializeJson(d, Serial);
    Serial.print("\n");
    return;
  }
  Wire.end();
  pinMode(OLED_SDA, INPUT);
  pinMode(OLED_SCL, INPUT);
  delay(5);
  d["sda_pin"] = OLED_SDA;
  d["scl_pin"] = OLED_SCL;
  d["sda_no_pullup"] = digitalRead(OLED_SDA);
  d["scl_no_pullup"] = digitalRead(OLED_SCL);
  pinMode(OLED_SDA, INPUT_PULLUP);
  pinMode(OLED_SCL, INPUT_PULLUP);
  delay(5);
  d["sda_pullup"] = digitalRead(OLED_SDA);
  d["scl_pullup"] = digitalRead(OLED_SCL);
  for (int swap = 0; swap < 2; swap++) {
    Wire.begin(swap ? OLED_SCL : OLED_SDA, swap ? OLED_SDA : OLED_SCL, 100000);
    JsonArray found = d[swap ? "found_swapped" : "found"].to<JsonArray>();
    for (uint8_t a = 0x08; a < 0x78; a++) {
      Wire.beginTransmission(a);
      if (Wire.endTransmission() == 0) {
        char hex[6];
        snprintf(hex, sizeof(hex), "0x%02X", a);
        found.add(hex);
      }
    }
    Wire.end();
  }
  initOled();
  d["oled"] = oledOk ? "berhasil dinyalakan" : "tidak ada";
  serializeJson(d, Serial);
  Serial.print("\n");
}

// UI task: button + OLED, independent of the network so it never freezes.
void uiTask(void *) {
  uint32_t lastBuild = 0, lastDraw = 0, lastLog = 0;
  for (;;) {
    serviceButton();
    uint32_t now = millis();
    bool rebuild = now - lastBuild >= 250;
    if (rebuild) {
      lastBuild = now;
      buildStatus(now);
    }
    if (rebuild || (animating && now - lastDraw >= 50)) {
      lastDraw = now;
      drawOled(now);
    }
    if (oledDumpRequested || now - lastLog >= 10000) {
      oledDumpRequested = false;
      lastLog = now;
      printOled();
    }
    vTaskDelay(pdMS_TO_TICKS(5));
  }
}

// ---------------------------------------------------------------- serial
void runCommand(String line) {
  line.trim();
  if (line == "show") return printSettings();
  if (line == "i2c") return i2cDiag();
  if (line == "diag buffers 1" || line == "diag buffers 2") {
    cameraBuffers = line.endsWith("1") ? 1 : 2;
    reinitCamera("diagnostic buffer count");
    return event("diag", line.c_str());
  }
  if (line.startsWith("diag bench ")) {
    IPAddress ip;
    if (!ip.fromString(line.substring(11))) return event("error", "bench needs an IPv4 address");
    WiFiClient tcp;
    if (!tcp.connect(ip, 19090, 2000)) return event("error", "diagnostic sink unavailable");
    uint8_t data[4096] = {};
    uint32_t started = millis();
    size_t sent = 0;
    while (sent < 262144 && (uint32_t)(millis() - started) < 8000) {
      int n = ::send(tcp.fd(), data, min(sizeof(data), (size_t)262144 - sent), MSG_DONTWAIT);
      if (n > 0) sent += n;
      else if (n == 0 || (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)) break;
      else delay(1);
    }
    uint32_t elapsed = millis() - started;
    ::shutdown(tcp.fd(), SHUT_WR);
    uint32_t until = millis();
    while (!tcp.available() && (uint32_t)(millis() - until) < 2000) delay(1);
    String received;
    while (tcp.available()) received += (char)tcp.read();
    tcp.stop();
    JsonDocument d;
    d["event"] = "bench";
    d["bytes_queued"] = sent;
    d["elapsed_ms"] = elapsed;
    d["receiver"] = received;
    d["camera_off"] = diagCameraOff;
    d["rssi"] = WiFi.RSSI();
    String out;
    serializeJson(d, out);
    return printLine(out);
  }
  if (line.startsWith("diag xclk ")) {
    int mhz = line.substring(10).toInt();
    if (mhz != 10 && mhz != 16 && mhz != 20) return event("error", "xclk MHz: 10, 16, 20");
    XCLK_HZ = (uint32_t)mhz * 1000000;
    reinitCamera("diagnostic XCLK change");
    return event("diag", line.c_str());
  }
  if (line == "diag phy bg" || line == "diag phy bgn") {
    ws.disconnect();
    WiFi.disconnect(false);
    uint8_t proto = WIFI_PROTOCOL_11B | WIFI_PROTOCOL_11G;
    if (line.endsWith("bgn")) proto |= WIFI_PROTOCOL_11N;
    esp_err_t err = esp_wifi_set_protocol(WIFI_IF_STA, proto);
    esp_wifi_set_bandwidth(WIFI_IF_STA, WIFI_BW_HT20);
    WiFi.reconnect();
    wifiStartedAt = millis();
    return event("diag", err == ESP_OK ? line.c_str() : "phy change failed");
  }
  if (line.startsWith("diag wifi ")) {
    String ssid = line.substring(10);
    for (int i = 0; i < netCount; i++) {
      if (nets[i].ssid != ssid) continue;
      ws.disconnect();
      WiFi.disconnect(false);
      WiFi.begin(nets[i].ssid.c_str(), nets[i].pass.c_str());
      wifiStartedAt = millis();
      return event("diag", "joining saved network");
    }
    return event("error", "network is not saved");
  }
  if (line == "diag gate on" || line == "diag gate off") {
    gateClockDuringSend = line.endsWith("on");
    return event("diag", line.c_str());
  }
  if (line.startsWith("diag tx ")) {
    int qdbm = line.substring(8).toInt();
    if (qdbm < 8 || qdbm > 78) return event("error", "tx power: 8..78 quarter-dBm");
    esp_err_t err = esp_wifi_set_max_tx_power((int8_t)qdbm);
    return event("diag", err == ESP_OK ? line.c_str() : "tx power failed");
  }
  // Temporary diagnostic modes auto-expire after 90 s; nothing is persisted.
  if (line == "diag pause" || line == "diag camera off" || line == "diag resume") {
    bool resume = line == "diag resume";
    if (resume) {
      if (diagCameraOff) {
        diagCameraOff = false;
        cameraReady = initCamera();
      }
      diagStreamPaused = false;
      diagUntil = 0;
      lastFrameOkAt = nextFrameAt = millis();
    } else {
      diagStreamPaused = true;
      diagUntil = millis() + 90000;
      if (line == "diag camera off" && cameraReady) {
        cameraReady = false;
        esp_camera_deinit();
#if CONFIG_IDF_TARGET_ESP32S3
        // Older camera drivers leave XCLK running after deinit on S3.
        esp_rom_gpio_connect_out_signal(XCLK_GPIO_NUM, SIG_GPIO_OUT_IDX, false, false);
        gpio_set_direction((gpio_num_t)XCLK_GPIO_NUM, GPIO_MODE_OUTPUT);
        gpio_set_level((gpio_num_t)XCLK_GPIO_NUM, 0);
#endif
        diagCameraOff = true;
      }
    }
    return event("diag", line.c_str());
  }
  if (line == "status") {
    JsonDocument d;
    d["event"] = "status";
    d["id"] = nodeId;
    d["wifi"] = WiFi.status() == WL_CONNECTED;
    d["ssid"] = WiFi.SSID();
    d["ip"] = WiFi.localIP().toString();
    d["rssi"] = WiFi.RSSI();
    d["gateway"] = gwState == GW_UP ? "up" : gwState == GW_DIALING ? "dialing" : "idle";
    d["gw_target"] = gwTarget;
    d["gw_proto2"] = gwProto2;
    d["camera"] = cameraReady;
    d["sensor"] = sensorName;
    d["xclk_hz"] = XCLK_HZ;
    d["xclk_drive"] = cameraXclkDrive();
    d["safe_mode"] = safeMode;
    d["ota_pending"] = otaPending && !otaConfirmed;
    d["reset"] = resetReasonText;
    d["sent"] = seq;
    d["heap"] = ESP.getFreeHeap();
    d["uptime_s"] = millis() / 1000;
    String out;
    serializeJson(d, out);
    return printLine(out);
  }
  if (line == "oled") {
    oledDumpRequested = true;
    return;
  }
  if (line == "wifi") {
    JsonDocument d;
    d["event"] = "wifi_list";
    JsonArray a = d["nets"].to<JsonArray>();
    for (int i = 0; i < netCount; i++) a.add(nets[i].ssid);
    String out;
    serializeJson(d, out);
    return printLine(out);
  }
  if (line.startsWith("wifi del ")) {
    delNet(line.substring(9).toInt());
    return event("saved", "wifi");
  }
  if (line == "alarm") {
    startAlarm("serial-test", "tes (serial)");
    return;
  }
  if (line == "alarm off") return stopAlarm("serial");
  if (line == "portal") return post(A_PORTAL);
  if (line == "reboot") {
    event("reboot");
    delay(200);
    ESP.restart();
  }
  if (line == "factory") return post(A_FACTORY);
  if (line.startsWith("set ")) {
    String rest = line.substring(4);
    int sp = rest.indexOf(' ');
    String key = sp < 0 ? rest : rest.substring(0, sp);
    String value = sp < 0 ? "" : rest.substring(sp + 1);
    if (key == "ssid") addNet(value, "");  // moves it to the front; "set pass" follows
    else if (key == "pass") {
      if (netCount) {
        nets[0].pass = value;
        saveNets();
      }
    } else if (key == "url" || key == "token" || key == "id") {
      prefs.putString(key.c_str(), value);
      Lock l;
      if (key == "url") prov.url = value;
      if (key == "token") prov.token = value;
      if (key == "id") nodeId = value;
    } else {
      return event("error", "unknown key");
    }
    return event("saved", key.c_str());
  }
  event("error", "unknown command");
}

void handleSerial() {
  static String line;
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      if (line.length()) runCommand(line);
      line = "";
    } else if (line.length() < 400) {
      line += c;
    }
  }
}

// ---------------------------------------------------------------- main
// we confirm the image ourselves (confirmOta). extern "C": the core's weak
// default lives in a C file; a C++ (mangled) definition would not replace it.
extern "C" bool verifyRollbackLater() { return true; }

void serviceActions() {
  Action a;
  while (xQueueReceive(actions, &a, 0) == pdTRUE) {
    switch (a) {
      case A_RESTART:
        event("reboot", "menu/app");
        delay(300);
        ESP.restart();
        break;
      case A_FACTORY:
        factoryReset();
        delay(300);
        ESP.restart();
        break;
      case A_PORTAL:
        if (portalActive) stopPortal("user");
        else startPortal();
        break;
      case A_SAVE_CFG:
        saveCfg();
        applyCamRotation();
        if (oledOk) oled.setRotation(cfg.oledRot);
        sendReported("local");
        break;
      case A_ID_CHANGED:
        event("id_changed", nodeId.c_str());
        if (mdnsUp) {
          MDNS.end();
          mdnsUp = false;
        }
        otaUp = false;
        candIndex = 0;
        dialNext();  // reconnect so the gateway sees the new id
        break;
      case A_MUTE: {
        JsonDocument d;
        d["type"] = "event";
        d["event"] = "mute";
        d["incident"] = mutedIncident;
        d["cmd_id"] = lastAlarmCmd;
        sendJson(d);
        break;
      }
      default: break;
    }
  }
}

void setup() {
  pinMode(RELAY_PIN, OUTPUT);
  digitalWrite(RELAY_PIN, LOW);  // buzzer off from the first instruction
  if (FLASH_LED_PIN >= 0) {
    pinMode(FLASH_LED_PIN, OUTPUT);
    digitalWrite(FLASH_LED_PIN, LOW);
  }
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  lock = xSemaphoreCreateMutex();
  actions = xQueueCreate(8, sizeof(Action));
  Serial.begin(115200);
  delay(300);

  esp_reset_reason_t rr = esp_reset_reason();
  resetReasonText = resetName(rr);
  if (rtcMagic != 0x5AFE6A7Eu) {
    rtcMagic = 0x5AFE6A7Eu;
    rtcBadBoots = 0;
  }
  bool bad = rr == ESP_RST_PANIC || rr == ESP_RST_INT_WDT || rr == ESP_RST_TASK_WDT || rr == ESP_RST_WDT ||
             rr == ESP_RST_BROWNOUT;
  rtcBadBoots = bad ? rtcBadBoots + 1 : 0;
  safeMode = rtcBadBoots >= 3;

  esp_ota_img_states_t st;
  if (esp_ota_get_state_partition(esp_ota_get_running_partition(), &st) == ESP_OK)
    otaPending = st == ESP_OTA_IMG_PENDING_VERIFY;

  // loop watchdog: a frame send can block for WEBSOCKETS_TCP_TIMEOUT
  esp_task_wdt_config_t wdt = {.timeout_ms = 30000, .idle_core_mask = 0, .trigger_panic = true};
  esp_task_wdt_reconfigure(&wdt);
  enableLoopWDT();

  WiFi.onEvent(onWifiEvent);
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.setAutoReconnect(true);
  WiFi.setScanMethod(WIFI_ALL_CHANNEL_SCAN);
  WiFi.setSortMethod(WIFI_CONNECT_AP_BY_SIGNAL);

  prefs.begin("stream", false);
  loadSettings();
  {
    JsonDocument d;
    d["event"] = "boot";
    d["fw"] = FW_VERSION;
    d["reset"] = resetReasonText;
    d["bad_boots"] = rtcBadBoots;
    d["safe_mode"] = safeMode;
    d["ota_pending"] = otaPending;
    String out;
    serializeJson(d, out);
    printLine(out);
  }
  printSettings();
  initOled();
  if (!safeMode) cameraReady = initCamera();
  else event("safe_mode", "camera off; Wi-Fi + OTA only");

  xTaskCreatePinnedToCore(uiTask, "ui", 6144, nullptr, 1, nullptr, 1);
  xTaskCreatePinnedToCore(alarmTask, "alarm", 3072, nullptr, 2, nullptr, 1);
  if (netCount == 0) post(A_PORTAL);  // no network yet: open the phone setup
}

void serviceStreamTest(uint32_t now) {
  bool start = streamTestStartAt && (int32_t)(now - streamTestStartAt) >= 0;
  bool finish = streamTestUntil && (int32_t)(now - streamTestUntil) >= 0;
  if (!start && !finish) return;
  if (start) {
    streamTestOriginal = prov;
    prov = streamTestTarget;
    streamTestStartAt = 0;
    streamTestUntil = now + streamTestDurationMs;
  } else {
    prov = streamTestOriginal;
    streamTestUntil = 0;
    streamTestTarget = {};
  }
  ws.disconnect();
  gwState = GW_IDLE;
  gwProto2 = false;
  candIndex = 0;
  event(start ? "stream_test_started" : "stream_test_restored");
}

void loop() {
  // each step gets a fresh millis(): callbacks inside a step (WebSocket,
  // Wi-Fi) stamp times after an older "now", and "now - stamp" would wrap
  handleSerial();
  serviceActions();
  servicePortal(millis());
  serviceWifi(millis());
  if (otaUp) ArduinoOTA.handle();
  if (!otaActive) {
    serviceStreamTest(millis());
    serviceGateway(millis());
    serviceStream(millis());
  }
  serviceHealth(millis());
  delay(1);
}
