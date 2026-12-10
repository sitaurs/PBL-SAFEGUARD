// Test firmware: the stock Arduino-ESP32 CameraWebServer example (plain HTTP
// MJPEG stream), used as a reference to compare against the stream firmware.
//
// Changes from the stock example, nothing else:
//  - Wi-Fi SSID/password are read from the stream firmware's NVS namespace
//    "stream" (set with tools/esp_config.py), so no password is in the source.
//  - Full-channel scan + strongest AP, the same AP choice the stream firmware makes.
//  - Prints IP, BSSID, channel and RSSI once connected.
//  - Camera buffers sized like the stream firmware (SVGA x2 in PSRAM, start
//    at VGA q12); the stock UXGA buffers failed to allocate on these boards.
//
// Web page:  http://<ip>/        Stream: http://<ip>:81/stream
// env httptest_ap: the board is the access point instead (see platformio.ini).
// Flash the stream firmware (firmware/) back afterwards; NVS settings survive.
#include <Arduino.h>
#include <Preferences.h>
#include "esp_camera.h"
#include <WiFi.h>

#include "board_config.h"

void startCameraServer();
void setupLedFlash();

#if defined(NO_CAMERA)
NetworkServer netTest(5001);

// Joins the stream firmware's saved Wi-Fi (NVS "stream") and serves the LAN
// upload test forever: a client sends "<kilobytes>\n", the board sends that much.
void wifiOnly() {
  Preferences prefs;
  prefs.begin("stream", true);
  String ssid = prefs.getString("ssid", ""), pass = prefs.getString("pass", "");
  prefs.end();
  WiFi.mode(WIFI_STA);
  WiFi.setScanMethod(WIFI_ALL_CHANNEL_SCAN);
  WiFi.setSortMethod(WIFI_CONNECT_AP_BY_SIGNAL);
  WiFi.begin(ssid.c_str(), pass.c_str());
  WiFi.setSleep(false);
  while (WiFi.status() != WL_CONNECTED) delay(200);
  Serial.printf("HTTPTEST nocam connected ip %s bssid %s ch %d rssi %d\n", WiFi.localIP().toString().c_str(),
                WiFi.BSSIDstr().c_str(), WiFi.channel(), WiFi.RSSI());
  netTest.begin();
  netTest.setNoDelay(true);
  static uint8_t chunk[1436];
  for (size_t i = 0; i < sizeof(chunk); i++) chunk[i] = (uint8_t)i;
  uint32_t lastLog = 0;
  for (;;) {
    NetworkClient c = netTest.accept();
    if (c) {
      c.setNoDelay(true);
      c.setTimeout(3);  // NetworkClient::setTimeout takes seconds
      size_t total = (size_t)constrain(c.readStringUntil('\n').toInt(), 1, 8192) * 1024, sent = 0;
      uint32_t t0 = millis();
      while (sent < total && c.connected() && millis() - t0 < 60000) {
        size_t n = c.write(chunk, min(sizeof(chunk), total - sent));
        if (!n) delay(1);
        sent += n;
      }
      c.stop();
      Serial.printf("HTTPTEST nocam sent %u KB in %lu ms\n", (unsigned)(sent / 1024), millis() - t0);
    }
    if (millis() - lastLog > 5000) {
      lastLog = millis();
      Serial.printf("HTTPTEST nocam rssi %d\n", WiFi.RSSI());
    }
    delay(2);
  }
}
#endif

void setup() {
  Serial.begin(115200);
  Serial.setDebugOutput(true);
  Serial.println();

  camera_config_t config = {};  // stock example leaves jpeg_buffer_size uninitialised -> malloc fails
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer = LEDC_TIMER_0;
  config.pin_d0 = Y2_GPIO_NUM;
  config.pin_d1 = Y3_GPIO_NUM;
  config.pin_d2 = Y4_GPIO_NUM;
  config.pin_d3 = Y5_GPIO_NUM;
  config.pin_d4 = Y6_GPIO_NUM;
  config.pin_d5 = Y7_GPIO_NUM;
  config.pin_d6 = Y8_GPIO_NUM;
  config.pin_d7 = Y9_GPIO_NUM;
  config.pin_xclk = XCLK_GPIO_NUM;
  config.pin_pclk = PCLK_GPIO_NUM;
  config.pin_vsync = VSYNC_GPIO_NUM;
  config.pin_href = HREF_GPIO_NUM;
  config.pin_sccb_sda = SIOD_GPIO_NUM;
  config.pin_sccb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn = PWDN_GPIO_NUM;
  config.pin_reset = RESET_GPIO_NUM;
#ifndef TEST_XCLK_MHZ
#define TEST_XCLK_MHZ 20
#endif
  config.xclk_freq_hz = TEST_XCLK_MHZ * 1000000;
  config.pixel_format = PIXFORMAT_JPEG;  // for streaming
  // Camera buffers exactly as in the stream firmware (firmware/src/main.cpp
  // initCamera), so the only difference left is HTTP server vs WebSocket.
  bool psram = psramFound();
  Serial.printf("HTTPTEST psram %d size %u free %u\n", (int)psram, ESP.getPsramSize(), ESP.getFreePsram());
  config.frame_size = psram ? FRAMESIZE_SVGA : FRAMESIZE_QVGA;
  config.jpeg_quality = 12;
  config.fb_count = psram ? 2 : 1;
  config.fb_location = psram ? CAMERA_FB_IN_PSRAM : CAMERA_FB_IN_DRAM;
  config.grab_mode = CAMERA_GRAB_LATEST;

#if defined(NO_CAMERA)
  // Wi-Fi-only test: the camera (and its XCLK) never starts. TCP port 5001
  // answers tools/net_test.py like the stream firmware does.
  wifiOnly();
  return;
#endif
  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    Serial.printf("Camera init failed with error 0x%x\n", err);
    return;
  }

  sensor_t *s = esp_camera_sensor_get();
  if (s->id.PID == OV3660_PID) {
    s->set_vflip(s, 1);
    s->set_brightness(s, 1);
    s->set_saturation(s, -2);
  }
  s->set_framesize(s, psram ? FRAMESIZE_VGA : FRAMESIZE_QVGA);  // same default as the stream firmware
  s->set_quality(s, 12);
#if defined(CAMERA_MODEL_ESP32S3_EYE)
  s->set_vflip(s, 1);
#endif

#if defined(LED_GPIO_NUM)
  setupLedFlash();
#endif

#if defined(TEST_AP_SSID)
  // Access-point mode: the board broadcasts its own Wi-Fi, so no other AP,
  // router or network policy sits between the camera and the viewer.
  WiFi.mode(WIFI_AP);
  WiFi.softAP(TEST_AP_SSID, TEST_AP_PASS, TEST_AP_CHANNEL);
  WiFi.setSleep(false);
  Serial.printf("HTTPTEST ap ssid %s ch %d ip %s\n", TEST_AP_SSID, TEST_AP_CHANNEL,
                WiFi.softAPIP().toString().c_str());
#else
  Preferences prefs;
  prefs.begin("stream", true);
  String ssid = prefs.getString("ssid", "");
  String pass = prefs.getString("pass", "");
  prefs.end();
  Serial.printf("HTTPTEST ssid '%s'\n", ssid.c_str());

  WiFi.mode(WIFI_STA);
  WiFi.setScanMethod(WIFI_ALL_CHANNEL_SCAN);
  WiFi.setSortMethod(WIFI_CONNECT_AP_BY_SIGNAL);
  WiFi.begin(ssid.c_str(), pass.c_str());
  WiFi.setSleep(false);
#if defined(TEST_TXPOWER)
  WiFi.setTxPower(TEST_TXPOWER);  // lower transmit power: smaller current peaks
#endif

  Serial.print("WiFi connecting");
  uint32_t tried = millis();
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
    if (millis() - tried > 20000) {  // network not up yet (e.g. hotspot off): retry
      Serial.printf("\nHTTPTEST still looking for '%s'\n", ssid.c_str());
      WiFi.disconnect();
      WiFi.begin(ssid.c_str(), pass.c_str());
      tried = millis();
    }
  }
  Serial.println("");
  Serial.printf("HTTPTEST connected ip %s bssid %s ch %d rssi %d sleep %d xclk %d txpower %d\n",
                WiFi.localIP().toString().c_str(), WiFi.BSSIDstr().c_str(),
                WiFi.channel(), WiFi.RSSI(), (int)WiFi.getSleep(), TEST_XCLK_MHZ, (int)WiFi.getTxPower());
#endif

  startCameraServer();
  Serial.println("Camera Ready!");
}

void loop() {
  delay(5000);
#if !defined(TEST_AP_SSID)
  Serial.printf("HTTPTEST ip %s rssi %d ch %d\n", WiFi.localIP().toString().c_str(), WiFi.RSSI(), WiFi.channel());
#endif
}
