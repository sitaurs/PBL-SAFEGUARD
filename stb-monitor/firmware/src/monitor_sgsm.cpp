// NodeMCU V3 monitor, SH1106 I2C SDA D2 / SCL D1, button D5 -> GND.
// Same interaction as the camera node: click = next, hold 2s = menu/OK/save.
// Display content/settings come from SGSM's rendered /oled endpoint.
#include <Arduino.h>
#include <ESP8266WiFi.h>
#include <ESP8266WebServer.h>
#include <DNSServer.h>
#include <LittleFS.h>
#include <U8g2lib.h>
#include <Wire.h>
#include "monitor_layout.h"

static_assert(sizeof(AP_PASS) > 8, "STB_AP_PASS must be configured when building");
static const char *FW_VERSION = "2.0.1-esp8266";
constexpr int BUTTON_PIN = 14, OLED_SDA = 4, OLED_SCL = 5;
constexpr uint16_t STATUS_PORT = 8090;
constexpr size_t MAX_BODY = 12288;
using monitor::Screen;
using monitor::Press;
using monitor::Action;

U8G2_SH1106_128X64_NONAME_F_HW_I2C oled(U8G2_R0, U8X8_PIN_NONE, OLED_SCL, OLED_SDA);
bool oledOk = false, fsOk = false, portalOn = false;
uint8_t oledAddress = 0;
uint32_t lastOledProbe = 0;
monitor::Layout layout;
monitor::UI ui;
monitor::Button button;
struct Config { String ssid = AP_SSID, pass = AP_PASS, host; bool automatic = true; } cfg;
ESP8266WebServer portal(80);
DNSServer dns;
String setupSsid, setupPassword, setupToken;
uint32_t receivedAt = 0, lastPollAt = 0, httpOk = 0, httpFail = 0, lastDrawAt = 0, lastLogAt = 0;
bool forcePoll = true;
int httpCode = 0;
char problem[64] = "Menunggu data SGSM";
String notice;
uint32_t noticeAt = 0;
char serialLine[32];
unsigned serialUsed = 0;

// GPIO edges are retained during the short, bounded TCP dial, so a complete
// click during that dial is not lost. Interrupts never draw or access flash.
struct Edge { uint32_t at; bool pressed; };
volatile Edge edges[16];
volatile uint8_t edgeRead = 0, edgeWrite = 0;
volatile bool edgeOverflow = false;
void IRAM_ATTR buttonEdge() {
  uint8_t next = (edgeWrite + 1) & 15;
  if (next == edgeRead) { edgeOverflow = true; return; }
  edges[edgeWrite].at = millis();
  edges[edgeWrite].pressed = digitalRead(BUTTON_PIN) == LOW;
  edgeWrite = next;
}

WiFiClient feed;
enum class Fetch { Idle, Headers, Body };
Fetch fetching = Fetch::Idle;
char body[MAX_BODY + 1], headerLine[256];
size_t bodyUsed = 0, contentLength = 0, headerUsed = 0, headerTotal = 0;
uint32_t fetchAt = 0;
bool firstHeader = true;

bool fresh(uint32_t now) {
  uint32_t maxAge = max(uint32_t(7000), layout.pollMs * 3);
  return layout.valid && WiFi.status() == WL_CONNECTED && uint32_t(now - receivedAt) < maxAge;
}
IPAddress gateway() {
  IPAddress ip;
  return cfg.host.length() && ip.fromString(cfg.host) ? ip : WiFi.gatewayIP();
}
void message(const String &text) { notice = text; noticeAt = millis(); lastDrawAt = 0; }
bool validConfig(const Config &c) {
  IPAddress ip;
  return c.ssid.length() >= 1 && c.ssid.length() <= 32 &&
    (c.pass.isEmpty() || (c.pass.length() >= 8 && c.pass.length() <= 63)) &&
    (c.host.isEmpty() || (ip.fromString(c.host) && ip != IPAddress(0, 0, 0, 0)));
}
bool saveConfig(const Config &c) {
  if (!fsOk || !validConfig(c)) return false;
  JsonDocument doc;
  doc["ssid"] = c.ssid; doc["pass"] = c.pass; doc["host"] = c.host; doc["automatic"] = c.automatic;
  File f = LittleFS.open("/monitor.tmp", "w");
  if (!f) return false;
  size_t written = serializeJson(doc, f), expected = measureJson(doc);
  f.close();
  if (written != expected) { LittleFS.remove("/monitor.tmp"); return false; }
  return LittleFS.rename("/monitor.tmp", "/monitor.json");
}
void loadConfig() {
  fsOk = LittleFS.begin();
  if (!fsOk) return;
  File f = LittleFS.open("/monitor.json", "r");
  if (!f || f.size() > 1024) return;
  JsonDocument doc;
  if (deserializeJson(doc, f)) return;
  Config c;
  c.ssid = doc["ssid"] | AP_SSID; c.pass = doc["pass"] | AP_PASS;
  c.host = doc["host"] | ""; c.automatic = doc["automatic"] | true;
  if (validConfig(c)) cfg = c;
}

void failFetch(const char *why) {
  snprintf(problem, sizeof(problem), "%s", why);
  ++httpFail; feed.stop(0); fetching = Fetch::Idle; lastPollAt = millis();
}
void finishFetch() {
  body[bodyUsed] = 0;
  monitor::PageMeta meta[monitor::MAX_PAGES];
  const char *why = nullptr;
  bool hadAlert = layout.valid && layout.pages[0].alert;
  if (!monitor::decodeLayout(body, bodyUsed, layout, meta, why)) { failFetch(why); return; }
  uint32_t now = millis();
  ui.install(meta, layout.count, now, layout.pages[0].alert && !hadAlert);
  receivedAt = now; ++httpOk; problem[0] = 0;
  feed.stop(0); fetching = Fetch::Idle; lastDrawAt = 0;
}
void serviceFeed() {
  uint32_t now = millis();
  if (fetching == Fetch::Idle) {
    if (portalOn || WiFi.status() != WL_CONNECTED || digitalRead(BUTTON_PIN) == LOW) return;
    if (!forcePoll && uint32_t(now - lastPollAt) < layout.pollMs) return;
    lastPollAt = now; forcePoll = false; httpCode = 0;
    // ESP8266 uses the client's timeout for TCP connect as well as writes.
    feed.setTimeout(120);
    if (!feed.connect(gateway(), STATUS_PORT)) { failFetch("Gateway tidak tersambung"); return; }
    feed.setNoDelay(true);
    const String request = "GET /oled HTTP/1.0\r\nHost: " + gateway().toString() +
      ":8090\r\nConnection: close\r\nAccept: application/json\r\n\r\n";
    if (feed.write(reinterpret_cast<const uint8_t *>(request.c_str()), request.length()) != request.length()) {
      failFetch("Permintaan gateway gagal"); return;
    }
    fetching = Fetch::Headers; fetchAt = millis();
    bodyUsed = headerUsed = headerTotal = contentLength = 0; firstHeader = true;
  }
  // Incremental reads leave button/menu/portal service running during a slow
  // or stalled response; a request has a fixed 3.5-second overall deadline.
  unsigned budget = 512;
  while (fetching != Fetch::Idle && feed.available() && budget--) {
    int byte = feed.read();
    if (byte < 0) break;
    if (fetching == Fetch::Body) {
      body[bodyUsed++] = char(byte);
      if (bodyUsed == contentLength) { finishFetch(); return; }
      continue;
    }
    if (++headerTotal > 2048) { failFetch("Header gateway terlalu besar"); return; }
    if (byte == '\r') continue;
    if (byte != '\n') {
      if (headerUsed + 1 >= sizeof(headerLine)) { failFetch("Header gateway terlalu panjang"); return; }
      headerLine[headerUsed++] = char(byte); continue;
    }
    headerLine[headerUsed] = 0;
    if (firstHeader) {
      firstHeader = false;
      if (sscanf(headerLine, "HTTP/%*s %d", &httpCode) != 1 || httpCode != 200) {
        failFetch(httpCode == 404 ? "Layanan /oled belum tersedia" : "HTTP gateway gagal"); return;
      }
    } else if (!headerUsed) {
      if (!contentLength || contentLength > MAX_BODY) { failFetch("Ukuran data OLED salah"); return; }
      fetching = Fetch::Body;
    } else if (!strncasecmp(headerLine, "Content-Length:", 15)) {
      char *end;
      contentLength = strtoul(headerLine + 15, &end, 10);
      while (*end == ' ' || *end == '\t') ++end;
      if (*end || contentLength > MAX_BODY) { failFetch("Data OLED terlalu besar"); return; }
    } else if (!strncasecmp(headerLine, "Transfer-Encoding:", 18)) {
      failFetch("Gateway perlu Content-Length"); return;
    }
    headerUsed = 0;
  }
  if (fetching != Fetch::Idle && uint32_t(millis() - fetchAt) >= 3500) failFetch("Gateway timeout");
  else if (fetching != Fetch::Idle && !feed.connected() && !feed.available()) failFetch("Jawaban gateway terputus");
}

String html(const String &s) {
  String out = s;
  out.replace("&", "&amp;"); out.replace("<", "&lt;"); out.replace(">", "&gt;");
  out.replace("\"", "&quot;"); out.replace("'", "&#39;"); return out;
}
bool setupRequest() { return portalOn && portal.client().localIP() == WiFi.softAPIP(); }
void setupPage() {
  if (!setupRequest()) { portal.send(403, "text/plain", "Gunakan Wi-Fi setup monitor"); return; }
  String page = F("<!doctype html><html lang=id><meta name=viewport content='width=device-width,initial-scale=1'>"
    "<meta charset=utf-8><title>Koneksi monitor SGSM</title><style>body{font:16px system-ui;max-width:34em;margin:32px auto;padding:16px}"
    "input,button{box-sizing:border-box;width:100%;padding:12px;margin:8px 0}label{display:block;margin-top:16px}</style>"
    "<h1>Koneksi monitor SGSM</h1><p>Atur koneksi NodeMCU ke gateway STB. Ini tidak mengubah Wi-Fi STB atau setelan kamera.</p>"
    "<form method=post action=/save><input type=hidden name=csrf value='");
  page += setupToken + "'><label>Nama Wi-Fi<input name=ssid maxlength=32 required value='" + html(cfg.ssid) +
    "'></label><label>Password Wi-Fi<input type=password name=pass maxlength=63 placeholder='Kosong: pertahankan password lama'></label>"
    "<label><input type=checkbox name=open value=1 style='width:auto'>Jaringan tanpa password</label>"
    "<label>IP layanan OLED gateway<input name=host maxlength=15 placeholder='Kosong: IP gateway Wi-Fi' value='" + html(cfg.host) +
    "'></label><p>Untuk STB-CAM, gunakan IP otomatis (biasanya 10.42.0.1), port 8090. "
    "Wi-Fi lain hanya bisa digunakan jika layanan OLED STB dapat diakses dari jaringan itu.</p>"
    "<button>Simpan dan sambungkan</button></form><p>Tahan tombol monitor 2 detik untuk menutup setup.</p></html>";
  portal.sendHeader("Cache-Control", "no-store"); portal.send(200, "text/html; charset=utf-8", page);
}
void saveSetup() {
  if (!setupRequest() || portal.arg("csrf") != setupToken) { portal.send(403, "text/plain", "Setup tidak valid"); return; }
  Config next = cfg;
  next.ssid = portal.arg("ssid"); next.host = portal.arg("host"); next.host.trim();
  if (portal.arg("open") == "1") next.pass = "";
  else if (portal.arg("pass").length()) next.pass = portal.arg("pass");
  if (!validConfig(next)) { portal.send(400, "text/plain", "Periksa SSID, password (8-63 karakter), dan IP gateway."); return; }
  if (!saveConfig(next)) { portal.send(500, "text/plain", "Setelan gagal disimpan. Koneksi sebelumnya dipertahankan."); return; }
  cfg = next;
  portal.send(200, "text/html; charset=utf-8", "<h1>Tersimpan</h1><p>Monitor sedang menyambungkan Wi-Fi baru. "
    "Tahan tombol 2 detik untuk menutup setup dan melihat status koneksi.</p>");
  feed.stop(0); fetching = Fetch::Idle;
  WiFi.disconnect(false); WiFi.begin(cfg.ssid.c_str(), cfg.pass.c_str()); forcePoll = true;
  message("Koneksi disimpan");
}
void openPortal() {
  feed.stop(0); fetching = Fetch::Idle;
  setupSsid = "SGSM-MON-" + String(ESP.getChipId(), HEX);
  char random[17];
  snprintf(random, sizeof(random), "%08lx", static_cast<unsigned long>(ESP.random())); setupPassword = random;
  snprintf(random, sizeof(random), "%08lx%08lx", static_cast<unsigned long>(ESP.random()),
           static_cast<unsigned long>(ESP.random())); setupToken = random;
  WiFi.mode(WIFI_AP_STA);
  if (!WiFi.softAP(setupSsid.c_str(), setupPassword.c_str())) {
    ui.screen = Screen::Menu; WiFi.mode(WIFI_STA); message("Setup WiFi gagal"); return;
  }
  portalOn = true; dns.start(53, "*", WiFi.softAPIP()); portal.begin();
}
void closePortal() {
  dns.stop(); portal.stop(); WiFi.softAPdisconnect(true); WiFi.mode(WIFI_STA);
  portalOn = false; setupPassword = ""; setupToken = ""; forcePoll = true;
}
void act(Action action) {
  if (action == Action::None) return;
  switch (action) {
    case Action::Sync: forcePoll = true; message("Sinkron diminta"); break;
    case Action::OpenPortal: openPortal(); break;
    case Action::ClosePortal: closePortal(); break;
    case Action::Restart: ESP.restart(); break;
    case Action::SaveAuto: {
      Config next = cfg; next.automatic = ui.automatic;
      if (saveConfig(next)) { cfg = next; message("Mode tersimpan"); }
      else { ui.automatic = cfg.automatic; message("Gagal simpan mode"); }
      break;
    }
    default: break;
  }
  lastDrawAt = 0;
}
void press(Press p, uint32_t now) {
  if (p == Press::None) return;
  // Network can be up to 120ms newer than the queued GPIO event. Keep UI
  // timestamps on the current clock; only debounce timing uses edge stamps.
  act(ui.press(p, now));
  lastDrawAt = 0;
}
void serviceButton() {
  bool overflow;
  noInterrupts(); overflow = edgeOverflow; edgeOverflow = false;
  if (overflow) edgeRead = edgeWrite;
  interrupts();
  if (overflow) button = monitor::Button();
  while (edgeRead != edgeWrite) {
    noInterrupts();
    uint32_t at = edges[edgeRead].at; bool down = edges[edgeRead].pressed;
    edgeRead = (edgeRead + 1) & 15;
    interrupts();
    press(button.update(down, at), millis());
  }
  press(button.update(digitalRead(BUTTON_PIN) == LOW, millis()), millis());
}

const char *const MENU[] = {"Pilih halaman", "Mode halaman", "Tampilan SGSM", "WiFi & gateway",
                          "Atur koneksi", "Sinkron ulang", "Restart monitor", "Keluar"};
void line(unsigned row, const String &text, bool inverted = false) {
  oled.setFont(u8g2_font_5x8_tr); oled.setDrawColor(1);
  if (inverted) { oled.drawBox(0, row * 8, 128, 8); oled.setDrawColor(0); }
  oled.drawUTF8(0, row * 8 + 7, text.c_str()); oled.setDrawColor(1);
}
String pageName(unsigned index) {
  if (index >= layout.count) return "Kembali";
  String name = layout.pages[index].rows[0].text; name.trim();
  return name;
}
void draw(uint32_t now) {
  if (!oledOk) return;
  oled.setFlipMode(layout.flip ? 1 : 0);
  // Keep navigation readable if SGSM intentionally sets the display to black.
  oled.setContrast(ui.screen == Screen::Status ? layout.contrast : max(uint8_t(40), layout.contrast));
  oled.clearBuffer();
  if (ui.screen == Screen::Status) {
    if (layout.valid) {
      const auto &p = layout.pages[ui.page];
      int y = layout.sy;
      for (unsigned i = 0; i < p.rowCount; ++i) {
        const auto &r = p.rows[i]; int height = r.big ? 16 : 8;
        oled.setFont(r.big ? u8g2_font_7x14_tr : u8g2_font_5x8_tr);
        oled.setDrawColor(1);
        if (r.inverted) { oled.drawBox(0, y, 128, height); oled.setDrawColor(0); }
        oled.drawUTF8(layout.sx, y + (r.big ? 13 : 7), r.text);
        y += height;
      }
      oled.setDrawColor(1);
      if (!fresh(now)) line(0, "DATA LAMA - cek gateway", true);
    } else {
      line(0, "MONITOR SGSM", true);
      line(1, WiFi.status() == WL_CONNECTED ? "WiFi: tersambung" : "WiFi: mencari...");
      line(2, cfg.ssid); line(3, "GW " + gateway().toString() + ":8090");
      line(4, problem); line(6, "SGSM: OLED STB"); line(7, "klik:hal tahan2s:menu");
    }
  } else if (ui.screen == Screen::Menu || ui.screen == Screen::PickPage) {
    bool pick = ui.screen == Screen::PickPage;
    unsigned cursor = pick ? ui.choice : unsigned(ui.item), count = pick ? ui.count + 1 : unsigned(monitor::ItemCount);
    line(0, String(pick ? "HALAMAN " : "MENU ") + (cursor + 1) + "/" + count, true);
    unsigned top = cursor >= 6 ? cursor - 5 : 0;
    for (unsigned row = 1, i = top; row <= 6 && i < count; ++row, ++i)
      line(row, String(i == cursor ? ">" : " ") + (pick ? pageName(i) : String(MENU[i])), i == cursor);
    line(7, "klik:turun tahan2s:OK");
  } else if (ui.screen == Screen::EditAuto) {
    line(0, "MODE HALAMAN", true); line(2, ui.editAuto ? "OTOMATIS dari SGSM" : "MANUAL pakai tombol", true);
    line(4, "Durasi mengikuti SGSM"); line(5, "Klik halaman: manual"); line(7, "klik:ganti tahan:simpan");
  } else if (ui.screen == Screen::DisplayInfo) {
    line(0, "TAMPILAN DARI SGSM", true); line(1, "Menu SGSM > OLED STB");
    line(2, "Halaman, baris, huruf"); line(3, "Rotasi, redup, kontras");
    line(4, "Kontras " + String(layout.contrast) + " rot " + (layout.flip ? "180" : "0"));
    line(5, "Ambil tiap " + String(layout.pollMs) + "ms"); line(7, "tahan2s:kembali");
  } else if (ui.screen == Screen::NetworkInfo) {
    line(0, "WIFI & GATEWAY", true); line(1, WiFi.status() == WL_CONNECTED ? WiFi.SSID() : cfg.ssid);
    line(2, "IP " + WiFi.localIP().toString()); line(3, "GW " + gateway().toString());
    line(4, "RSSI " + String(WiFi.RSSI()) + "dBm ch" + WiFi.channel());
    line(5, String(fresh(now) ? "SGSM OK" : "SGSM PUTUS") + " HTTP " + httpCode);
    line(6, "OK " + String(httpOk) + " gagal " + httpFail); line(7, "tahan2s:kembali");
  } else if (ui.screen == Screen::Confirm) {
    line(0, "RESTART MONITOR?", true); line(2, "Hanya NodeMCU ini");
    line(3, "STB/kamera tetap jalan"); line(4, " BATAL", !ui.confirm); line(5, " YA", ui.confirm);
    line(7, "klik:ganti tahan2s:OK");
  } else if (ui.screen == Screen::Portal) {
    line(0, "SETUP KONEKSI", true); line(1, setupSsid); line(2, "Pass: " + setupPassword);
    line(3, WiFi.softAPIP().toString()); line(4, "Buka lewat HP/laptop");
    line(5, "Sisa " + String((monitor::PORTAL_TIMEOUT_MS - min(monitor::PORTAL_TIMEOUT_MS, uint32_t(now - ui.portalAt))) / 1000) + "s");
    line(7, "tahan2s:keluar");
  }
  if (notice.length() && uint32_t(now - noticeAt) < 1600) line(6, notice, true);
  oled.sendBuffer();
}
void logStatus() {
  JsonDocument doc;
  doc["event"] = "monitor"; doc["fw"] = FW_VERSION; doc["wifi"] = WiFi.status() == WL_CONNECTED;
  doc["rssi"] = WiFi.RSSI(); doc["ip"] = WiFi.localIP().toString(); doc["gateway"] = gateway().toString();
  doc["http_ok"] = httpOk; doc["http_fail"] = httpFail; doc["http_code"] = httpCode;
  doc["oled"] = oledOk; doc["button_gpio"] = BUTTON_PIN; doc["screen"] = int(ui.screen);
  doc["oled_addr"] = oledAddress; doc["button_down"] = digitalRead(BUTTON_PIN) == LOW;
  doc["automatic"] = ui.automatic; doc["page"] = ui.page + 1; doc["page_id"] = ui.pageId();
  doc["fresh"] = fresh(millis()); doc["free_heap"] = ESP.getFreeHeap(); doc["fs"] = fsOk;
  doc["poll_ms"] = layout.pollMs; doc["contrast"] = layout.contrast; doc["flip"] = layout.flip;
  JsonArray pages = doc["pages"].to<JsonArray>();
  for (unsigned p = 0; p < layout.count; ++p) {
    JsonArray rows = pages.add<JsonArray>();
    for (unsigned i = 0; i < layout.pages[p].rowCount; ++i) {
      const auto &r = layout.pages[p].rows[i]; rows.add(r.inverted ? "[" + String(r.text) + "]" : String(r.text));
    }
  }
  // Passwords and setup token are never sent to serial.
  serializeJson(doc, Serial); Serial.println();
}
void probeOled(bool verbose = false) {
  lastOledProbe = millis();
  Wire.begin(OLED_SDA, OLED_SCL); Wire.setClock(100000); oled.setBusClock(100000);
  JsonDocument report;
  JsonArray addresses = report["addresses"].to<JsonArray>();
  unsigned errors = 0;
  uint8_t found = 0;
  const unsigned begin = verbose ? 8 : 0x3C, end = verbose ? 0x77 : 0x3D;
  for (unsigned address = begin; address <= end; ++address) {
    Wire.beginTransmission(static_cast<uint8_t>(address));
    uint8_t result = Wire.endTransmission();
    if (result == 0) {
      addresses.add(address);
      if (address == 0x3C || address == 0x3D) found = address;
    } else if (result != 2) ++errors;
    yield();
  }
  if (found) {
    oledAddress = found; oled.setI2CAddress(found * 2); oledOk = oled.begin(); lastDrawAt = 0;
  } else { oledOk = false; oledAddress = 0; }
  if (verbose) {
    report["event"] = "i2c"; report["sda_gpio"] = OLED_SDA; report["scl_gpio"] = OLED_SCL;
    report["sda_level"] = digitalRead(OLED_SDA); report["scl_level"] = digitalRead(OLED_SCL);
    report["clock_hz"] = 100000; report["errors"] = errors; report["oled"] = oledOk;
    serializeJson(report, Serial); Serial.println();
  }
}
void serialCommand(const String &command) {
  if (command == "oled" || command == "status") logStatus();
  else if (command == "click") press(Press::Click, millis());
  else if (command == "hold") press(Press::Hold, millis());
  else if (command == "sync") forcePoll = true;
  else if (command == "i2c") probeOled(true);
}
void setup() {
  Serial.begin(115200); Serial.setTimeout(20);
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(BUTTON_PIN), buttonEdge, CHANGE);
  delay(80);  // let the OLED supply settle before its first address probe
  probeOled();
  loadConfig(); ui.automatic = cfg.automatic;
  WiFi.persistent(false); WiFi.mode(WIFI_STA); WiFi.setAutoReconnect(true);
  WiFi.begin(cfg.ssid.c_str(), cfg.pass.c_str());
  portal.on("/", HTTP_GET, setupPage); portal.on("/save", HTTP_POST, saveSetup);
  portal.onNotFound(setupPage);
  Serial.printf("{\"event\":\"boot\",\"fw\":\"%s\",\"oled\":%s,\"oled_addr\":%u,\"button_gpio\":14}\n",
                FW_VERSION, oledOk ? "true" : "false", oledAddress);
  draw(millis());
}
void loop() {
  serviceButton();
  if (portalOn) { dns.processNextRequest(); portal.handleClient(); }
  serviceFeed();
  serviceButton();
  uint32_t now = millis(); act(ui.tick(now, fresh(now)));
  while (Serial.available()) {
    char c = char(Serial.read());
    if (c == '\n') { serialLine[serialUsed] = 0; serialCommand(serialLine); serialUsed = 0; }
    else if (c != '\r' && serialUsed + 1 < sizeof(serialLine)) serialLine[serialUsed++] = c;
  }
  if (!oledOk && uint32_t(now - lastOledProbe) >= 5000) probeOled();
  if (!lastDrawAt || uint32_t(now - lastDrawAt) >= 250) { draw(now); lastDrawAt = now ? now : 1; }
  if (uint32_t(now - lastLogAt) >= 5000) { logStatus(); lastLogAt = now; }
  delay(5);
}
