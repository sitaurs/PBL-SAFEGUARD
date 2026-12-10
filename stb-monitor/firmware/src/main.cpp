// Wireless status monitor for the Armbian STB on an SH1106 128x64 I2C OLED.
// NodeMCU V3 ESP8266: VCC 3V3, GND GND, SDA D2 (GPIO4), SCL D1 (GPIO5).
//
// The ESP32 joins the STB's access point (STB-CAM) and every 2 s fetches
// http://<gateway>:8090/status, a JSON snapshot served by stb_status.py on the
// STB. Wiring (ESP32 DevKit): OLED VCC 3V3, GND GND, SDA GPIO21, SCL GPIO22.
// The board also runs without the OLED; it then only logs on serial.
//
// Two pages alternate every PAGE_MS:
//   1/2 STB   - CPU, temperature, RAM, disk, LAN/AP addresses, internet, sbx
//   2/2 RELAY - the camera relay (relay/relay.py): per camera fps and KB/s
//               through the relay, Wi-Fi signal, target fps/frame size from
//               the sbx and its APD result; last error and last disconnect.
// Highlighted (inverted) lines mark problems or an APD violation.
//
// Serial 115200: one JSON line every 5 s with Wi-Fi/HTTP state and the lines
// of both pages ([brackets] = highlighted). Command `oled` prints it now.
#include <Arduino.h>
#include <ArduinoJson.h>
#include <U8g2lib.h>
#include <Wire.h>
#if defined(ESP8266)
#include <ESP8266HTTPClient.h>
#include <ESP8266WiFi.h>
#else
#include <HTTPClient.h>
#include <WiFi.h>
#endif

#ifndef AP_SSID
#error "build flag AP_SSID missing (platformio.ini)"
#endif
static_assert(sizeof(AP_PASS) > 8, "set STB_AP_PASS in the environment when building (see platformio.ini)");

#if defined(ESP8266)
static const char *FW_VERSION = "1.1.1-esp8266";
static const int OLED_SDA = 4, OLED_SCL = 5;
// Keep the handlers alive for the lifetime of the ESP8266 Wi-Fi connection.
WiFiEventHandler wifiDisconnectedHandler, wifiGotIpHandler;
#else
static const char *FW_VERSION = "1.1.0";
static const int OLED_SDA = 21, OLED_SCL = 22;
#endif
static const uint16_t STATUS_PORT = 8090;
static const uint32_t POLL_MS = 2000, STALE_MS = 7000, LOG_MS = 5000, PAGE_MS = 5000;
static const int PAGES = 2, ROWS = 8, COLS = 25;  // 25 characters of the 5x8 font fit in 128 px

U8G2_SH1106_128X64_NONAME_F_HW_I2C oled(U8G2_R0, U8X8_PIN_NONE, OLED_SCL, OLED_SDA);
bool oledOk = false;
uint8_t oledAddr = 0;

JsonDocument status;  // last good /status answer
uint32_t statusAt = 0, lastPoll = 0, lastLog = 0;
uint32_t httpOk = 0, httpFail = 0;
int lastHttpCode = 0;
volatile uint8_t wifiReason = 0;

String lines[PAGES][ROWS];
bool invert[PAGES][ROWS];

void setLine(int page, int i, bool inv, const char *fmt, ...) {
  char b[64];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(b, sizeof(b), fmt, ap);
  va_end(ap);
  b[COLS] = 0;
  lines[page][i] = b;
  invert[page][i] = inv;
}

void clearPage(int page) {
  for (int i = 0; i < ROWS; i++) setLine(page, i, false, "");
}

// Header: title on the left, page number on the right.
void header(int page, bool inv, const char *title) {
  char b[COLS + 1];
  snprintf(b, sizeof(b), "%-*.*s %c/%c", COLS - 4, COLS - 4, title, '1' + page, '0' + PAGES);
  setLine(page, 0, inv, "%s", b);
}

String duration(unsigned long s) {
  char b[16];
  if (s >= 86400) snprintf(b, sizeof(b), "%lud%luh", s / 86400, (s / 3600) % 24);
  else if (s >= 3600) snprintf(b, sizeof(b), "%luh%02lum", s / 3600, (s / 60) % 60);
  else if (s >= 60) snprintf(b, sizeof(b), "%lum%02lus", s / 60, s % 60);
  else snprintf(b, sizeof(b), "%lus", s);
  return b;
}

// Short form for headers: 45s, 28m, 1h05, 2d3h.
String brief(unsigned long s) {
  char b[12];
  if (s >= 86400) snprintf(b, sizeof(b), "%lud%luh", s / 86400, (s / 3600) % 24);
  else if (s >= 3600) snprintf(b, sizeof(b), "%luh%02lu", s / 3600, (s / 60) % 60);
  else if (s >= 60) snprintf(b, sizeof(b), "%lum", s / 60);
  else snprintf(b, sizeof(b), "%lus", s);
  return b;
}

String ago(unsigned long s) {
  char b[12];
  if (s >= 3600) snprintf(b, sizeof(b), "%luj", s / 3600);
  else if (s >= 60) snprintf(b, sizeof(b), "%lum", s / 60);
  else snprintf(b, sizeof(b), "%lus", s);
  return b;
}

const char *wifiReasonText(uint8_t r) {
  switch (r) {
#if defined(ESP8266)
    case WIFI_DISCONNECT_REASON_NO_AP_FOUND: return "STB-CAM tdk ketemu";
    case WIFI_DISCONNECT_REASON_AUTH_FAIL:
    case WIFI_DISCONNECT_REASON_AUTH_EXPIRE:
    case WIFI_DISCONNECT_REASON_4WAY_HANDSHAKE_TIMEOUT:
    case WIFI_DISCONNECT_REASON_HANDSHAKE_TIMEOUT: return "password salah?";
    case WIFI_DISCONNECT_REASON_BEACON_TIMEOUT: return "sinyal hilang";
#else
    case WIFI_REASON_NO_AP_FOUND: return "STB-CAM tdk ketemu";
    case WIFI_REASON_AUTH_FAIL:
    case WIFI_REASON_AUTH_EXPIRE:
    case WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT:
    case WIFI_REASON_HANDSHAKE_TIMEOUT: return "password salah?";
    case WIFI_REASON_BEACON_TIMEOUT: return "sinyal hilang";
#endif
    default: return nullptr;
  }
}

#if !defined(ESP8266)
void onWifiEvent(arduino_event_id_t id, arduino_event_info_t info) {
  if (id == ARDUINO_EVENT_WIFI_STA_DISCONNECTED) wifiReason = info.wifi_sta_disconnected.reason;
  else if (id == ARDUINO_EVENT_WIFI_STA_GOT_IP) wifiReason = 0;
}
#endif

void poll() {
  if (WiFi.status() != WL_CONNECTED) return;
  WiFiClient client;
  HTTPClient http;
#if !defined(ESP8266)
  http.setConnectTimeout(1500);
#endif
  http.setTimeout(1500);
  String url = "http://" + WiFi.gatewayIP().toString() + ":" + STATUS_PORT + "/status";
  if (!http.begin(client, url)) {
    httpFail++;
    return;
  }
  lastHttpCode = http.GET();
  if (lastHttpCode == 200) {
    JsonDocument d;
    if (!deserializeJson(d, http.getString()) && d["host"].is<const char *>()) {
      status = d;
      statusAt = millis();
      httpOk++;
    } else {
      httpFail++;  // {} right after the STB service starts, or a bad answer
    }
  } else {
    httpFail++;
  }
  http.end();
}

const char *okText(JsonVariantConst v) { return v.isNull() ? "?" : v.as<bool>() ? "OK" : "PUTUS"; }

int totalViolations(JsonVariantConst rl) {
  int n = 0;
  for (JsonVariantConst c : rl["cams"].as<JsonArrayConst>()) {
    JsonVariantConst age = c["det_age_s"];
    if (!age.isNull() && age.as<int>() <= 5) n += c["violations"] | 0;
  }
  return n;
}

// Pages shown while Wi-Fi or the STB service is not answering (same on both pages).
bool buildOffline(uint32_t now) {
  bool wifiUp = WiFi.status() == WL_CONNECTED;
  if (wifiUp && statusAt) return false;
  for (int p = 0; p < PAGES; p++) {
    clearPage(p);
    char title[24];
    snprintf(title, sizeof(title), "STB MONITOR v%s", FW_VERSION);
    header(p, true, title);
    if (!wifiUp) {
      const char *why = wifiReasonText(wifiReason);
      setLine(p, 1, why != nullptr, "WiFi: %s", why ? why : "mencari STB-CAM");
      setLine(p, 3, false, "Pastikan STB menyala");
      setLine(p, 4, false, "dan AP STB-CAM aktif.");
      setLine(p, 7, false, "mencoba %s", duration(now / 1000).c_str());
    } else {
      setLine(p, 1, false, "WiFi OK %ddBm", WiFi.RSSI());
      setLine(p, 2, false, "IP %s", WiFi.localIP().toString().c_str());
      setLine(p, 3, httpFail > 2, "STB:%u %s", STATUS_PORT, httpFail ? "tidak jawab" : "menunggu...");
      setLine(p, 4, false, "kode HTTP %d", lastHttpCode);
      setLine(p, 5, false, "cek di STB: systemctl");
      setLine(p, 6, false, "  status stb-status");
      setLine(p, 7, false, "gagal %lu", httpFail);
    }
  }
  return true;
}

void buildStb(uint32_t now, bool fresh) {
  const int P = 0;
  JsonDocument &s = status;
  clearPage(P);
  char title[32];
  if (fresh) {
    String t = String(s["time"] | "");
    snprintf(title, sizeof(title), "%s %s up %s", s["host"] | "stb", t.substring(0, 5).c_str(),
             brief(s["uptime_s"] | 0).c_str());
  } else {
    snprintf(title, sizeof(title), "STB TDK JAWAB %lus", static_cast<unsigned long>((now - statusAt) / 1000));
  }
  header(P, true, title);
  int cpu = s["cpu_pct"].isNull() ? -1 : s["cpu_pct"].as<int>();
  int temp = s["temp_c"] | 0;
  setLine(P, 1, temp >= 75, "CPU %d%% %dC load %.2f", cpu, temp, s["load1"] | 0.0f);
  setLine(P, 2, false, "RAM %d/%dM disk %.1fG", s["ram_used_mb"] | 0, s["ram_total_mb"] | 0,
          (s["disk_free_mb"] | 0) / 1024.0f);
  const char *lan = s["lan_ip"] | "";
  setLine(P, 3, !*lan, "LAN %s", *lan ? lan : "tidak ada");
  setLine(P, 4, false, "AP %s klien %d", s["ap_ip"] | "-", s["ap_clients"] | 0);
  bool internet = s["internet"] | false;
  bool sbx = s["sbx"] | false;
  setLine(P, 5, !s["internet"].isNull() && (!internet || !sbx), "internet %s sbx %s", okText(s["internet"]),
          okText(s["sbx"]));
  const char *relay = s["relay"] | "?";
  bool relayOk = !strcmp(relay, "active");
  JsonVariantConst rl = s["rl"];
  int active = rl.isNull() ? (s["relay_cams"] | 0) : (rl["active"] | 0);
  int viol = rl.isNull() ? 0 : totalViolations(rl);
  if (!relayOk) setLine(P, 6, true, "relay %s!", relay);
  else if (viol) setLine(P, 6, true, "relay OK kam %d LANGGAR %d", active, viol);
  else if (s["sbx_cams"].isNull()) setLine(P, 6, false, "relay OK kamera %d", active);
  else setLine(P, 6, false, "relay OK kam %d sbx %d", active, s["sbx_cams"] | 0);
  setLine(P, 7, false, "mon %ddBm %s", WiFi.RSSI(), fresh ? "data baru" : "data lama");
}

void buildRelay(uint32_t now, bool fresh) {
  const int P = 1;
  JsonDocument &s = status;
  clearPage(P);
  const char *relay = s["relay"] | "?";
  JsonVariantConst rl = s["rl"];
  if (strcmp(relay, "active") != 0 || rl.isNull()) {
    header(P, true, "RELAY MATI");
    setLine(P, 1, true, "flint-relay: %s", relay);
    setLine(P, 3, false, "kamera tidak bisa kirim");
    setLine(P, 4, false, "ke sbx lewat STB.");
    setLine(P, 6, false, "cek di STB: systemctl");
    setLine(P, 7, false, "  status flint-relay");
    return;
  }
  char title[32];
  snprintf(title, sizeof(title), "RELAY up %s%s", brief(rl["up_s"] | 0).c_str(), fresh ? "" : " LAMA");
  header(P, true, title);
  int active = rl["active"] | 0;
  int fail = rl["fail"] | 0;
  setLine(P, 1, fail > 0 && active == 0, "%dkam %dK/s kon%d gagal%d", active, rl["kbps"] | 0, rl["conn"] | 0, fail);

  JsonArrayConst cams = rl["cams"].as<JsonArrayConst>();
  int row = 2;
  for (JsonVariantConst c : cams) {
    if (row > 6) break;  // two lines per camera; three cameras fit
    const char *id = c["id"] | "?";
    if (strcmp(c["state"] | "", "up") != 0) {
      setLine(P, row++, false, "%-6.6s konek ke sbx...", id);
      setLine(P, row++, false, " %s", duration(c["up_s"] | 0).c_str());
      continue;
    }
    JsonVariantConst rssi = c["rssi"];
    if (rssi.isNull()) setLine(P, row++, false, "%-6.6s%4.1ff %3dK", id, c["fps"] | 0.0f, c["kbps"] | 0);
    else setLine(P, row++, (c["rssi"] | 0) < -75, "%-6.6s%4.1ff %3dK %ddB", id, c["fps"] | 0.0f, c["kbps"] | 0,
                 rssi.as<int>());
    const char *fs = c["framesize"] | "-";
    float target = c["target_fps"] | 0.0f;
    JsonVariantConst age = c["det_age_s"];
    if (age.isNull() || age.as<int>() > 5) {
      setLine(P, row++, false, " %s tgt%.0f tunggu deteksi", fs, target);
    } else if ((c["violations"] | 0) > 0) {
      setLine(P, row++, true, " LANGGAR %d/%d %s tgt%.0f", c["violations"] | 0, c["persons"] | 0, fs, target);
    } else if ((c["persons"] | 0) > 0) {
      setLine(P, row++, false, " APD OK %dorg %s tgt%.0f", c["persons"] | 0, fs, target);
    } else {
      setLine(P, row++, false, " tdk ada orang %s tgt%.0f", fs, target);
    }
  }
  if (cams.size() == 0) {
    setLine(P, 2, false, "belum ada kamera.");
    setLine(P, 3, false, "URL kamera:");
    setLine(P, 4, false, "ws://10.42.0.1:8081");
    setLine(P, 5, false, "  /ws/camera");
    row = 6;
  }
  // Remaining rows: last error, then last disconnect.
  if (row <= 7 && !rl["err"].isNull()) {
    int errAgo = rl["err_ago"] | 0;
    setLine(P, row++, errAgo < 60, "err %s %s", rl["err"] | "", ago(errAgo).c_str());
  }
  if (row <= 7 && !rl["close_cam"].isNull()) {
    setLine(P, row++, false, "putus %s %s lalu", rl["close_cam"] | "?", ago(rl["close_ago"] | 0).c_str());
  }
  if (row <= 7 && rl["err"].isNull() && rl["close_cam"].isNull()) setLine(P, row++, false, "tidak ada error/putus");
  if (cams.size() > 3) setLine(P, 7, false, "+%d kamera lain", (int)cams.size() - 3);
}

void build(uint32_t now) {
  if (buildOffline(now)) return;
  bool fresh = now - statusAt < STALE_MS;
  buildStb(now, fresh);
  buildRelay(now, fresh);
}

void draw(int page) {
  if (!oledOk) return;
  oled.clearBuffer();
  oled.setFont(u8g2_font_5x8_tr);
  for (int i = 0; i < ROWS; i++) {
    int y = i * 8;
    if (invert[page][i]) {
      oled.setDrawColor(1);
      oled.drawBox(0, y, 128, 8);
      oled.setDrawColor(0);
    } else {
      oled.setDrawColor(1);
    }
    oled.drawStr(0, y + 7, lines[page][i].c_str());
  }
  oled.setDrawColor(1);
  oled.sendBuffer();
}

void logLine() {
  JsonDocument d;
  d["event"] = "monitor";
  d["fw"] = FW_VERSION;
  d["wifi"] = WiFi.status() == WL_CONNECTED;
  d["rssi"] = WiFi.RSSI();
  d["ip"] = WiFi.localIP().toString();
  d["http_ok"] = httpOk;
  d["http_fail"] = httpFail;
  d["http_code"] = lastHttpCode;
  d["oled"] = oledOk;
#if defined(ESP8266)
  d["free_heap"] = ESP.getFreeHeap();
#endif
  JsonArray pages = d["pages"].to<JsonArray>();
  for (int p = 0; p < PAGES; p++) {
    JsonArray a = pages.add<JsonArray>();
    for (int i = 0; i < ROWS; i++) a.add(invert[p][i] ? "[" + lines[p][i] + "]" : lines[p][i]);
  }
  String out;
  serializeJson(d, out);
  Serial.print(out + "\n");
}

void setup() {
  Serial.begin(115200);
  delay(200);
  Wire.begin(OLED_SDA, OLED_SCL);
  Wire.setClock(400000);
  for (uint8_t a : {0x3C, 0x3D}) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      oledAddr = a;
      break;
    }
  }
  if (oledAddr) {
    oled.setI2CAddress(oledAddr * 2);
    oledOk = oled.begin();
  }
  Serial.printf("{\"event\":\"boot\",\"fw\":\"%s\",\"oled\":%s,\"oled_addr\":\"0x%02X\"}\n", FW_VERSION,
                oledOk ? "true" : "false", oledAddr);
  for (int p = 0; p < PAGES; p++) clearPage(p);
  char title[24];
  snprintf(title, sizeof(title), "STB MONITOR v%s", FW_VERSION);
  header(0, true, title);
  setLine(0, 2, false, "menyambung ke STB-CAM...");
  draw(0);

#if defined(ESP8266)
  WiFi.persistent(false);
  wifiDisconnectedHandler = WiFi.onStationModeDisconnected([](const WiFiEventStationModeDisconnected &e) {
    wifiReason = e.reason;
  });
  wifiGotIpHandler = WiFi.onStationModeGotIP([](const WiFiEventStationModeGotIP &) {
    wifiReason = 0;
  });
#else
  WiFi.onEvent(onWifiEvent);
#endif
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(AP_SSID, AP_PASS);
}

void loop() {
  uint32_t now = millis();
  static int shown = -1;
  int page = (now / PAGE_MS) % PAGES;
  if (now - lastPoll >= POLL_MS) {
    lastPoll = now;
    poll();
    now = millis();
    build(now);
    draw(page);
    shown = page;
  } else if (page != shown) {
    draw(page);  // flip pages on time, between polls
    shown = page;
  }
  while (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();
    if (cmd == "oled") lastLog = 0;
  }
  if (!lastLog || now - lastLog >= LOG_MS) {
    lastLog = now ? now : 1;
    logLine();
  }
  delay(20);
}
