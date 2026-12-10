#include <Arduino.h>
#include "esp_camera.h"
#include <WiFi.h>
#include <Preferences.h>
#include <ArduinoJson.h>
#include "board_config.h"
#include "camera_diag.h"
#ifdef TEST_CAMERA_DIAG
#include "esp_rom_gpio.h"
#include "soc/gpio_sig_map.h"
#include "driver/gpio.h"
static camera_config_t diagnosticConfig;
bool diagnosticCameraEnable(bool enabled) {
  if (!enabled) {
    if (esp_camera_deinit()!=ESP_OK) return false;
    esp_rom_gpio_connect_out_signal(XCLK_GPIO_NUM, SIG_GPIO_OUT_IDX, false, false);
    gpio_set_direction((gpio_num_t)XCLK_GPIO_NUM, GPIO_MODE_OUTPUT);
    gpio_set_level((gpio_num_t)XCLK_GPIO_NUM, 0);
    return true;
  }
  if (esp_camera_init(&diagnosticConfig)!=ESP_OK) return false;
  sensor_t *s=esp_camera_sensor_get();
  s->set_framesize(s, FRAMESIZE_VGA);
  s->set_vflip(s, 1);
  diagApplyBootDrive();
  return true;
}
#endif

// ===========================
// Select camera model in board_config.h
// ===========================
#include "board_config.h"

// ===========================
// Enter your WiFi credentials
// ===========================
String savedSsid, savedPassword;
#ifdef TEST_CAMERA_SOFTAP
static const char *AP_SSID = "CAM2-TEST";
static const char *AP_PASSWORD = "cam2-test-2026";
#endif

void startCameraServer();
void setupLedFlash();

void setup() {
  Serial.begin(115200);
  Serial.setDebugOutput(true);
  Serial.println();

  camera_config_t config = {};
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
  config.xclk_freq_hz = 20000000;
  config.frame_size = FRAMESIZE_UXGA;
  config.pixel_format = PIXFORMAT_JPEG;  // for streaming
  //config.pixel_format = PIXFORMAT_RGB565; // for face detection/recognition
  config.grab_mode = CAMERA_GRAB_WHEN_EMPTY;
  config.fb_location = CAMERA_FB_IN_PSRAM;
  config.jpeg_quality = 12;
  config.fb_count = 1;

  // if PSRAM IC present, init with UXGA resolution and higher JPEG quality
  //                      for larger pre-allocated frame buffer.
  if (config.pixel_format == PIXFORMAT_JPEG) {
    if (psramFound()) {
      config.jpeg_quality = 10;
      config.fb_count = 2;
      config.grab_mode = CAMERA_GRAB_LATEST;
    } else {
      // Limit the frame size when PSRAM is not available
      config.frame_size = FRAMESIZE_SVGA;
      config.fb_location = CAMERA_FB_IN_DRAM;
    }
  } else {
    // Best option for face detection/recognition
    config.frame_size = FRAMESIZE_240X240;
#if CONFIG_IDF_TARGET_ESP32S3
    config.fb_count = 2;
#endif
  }

#if defined(CAMERA_MODEL_ESP_EYE)
  pinMode(13, INPUT_PULLUP);
  pinMode(14, INPUT_PULLUP);
#endif

  // camera init
#ifdef TEST_CAMERA_DIAG
  diagnosticConfig = config;
#endif
  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    Serial.printf("Camera init failed with error 0x%x", err);
    return;
  }

  sensor_t *s = esp_camera_sensor_get();
  // initial sensors are flipped vertically and colors are a bit saturated
  if (s->id.PID == OV3660_PID) {
    s->set_vflip(s, 1);        // flip it back
    s->set_brightness(s, 1);   // up the brightness just a bit
    s->set_saturation(s, -2);  // lower the saturation
  }
  // drop down frame size for higher initial frame rate
  if (config.pixel_format == PIXFORMAT_JPEG) {
#ifdef TEST_CAMERA_SOFTAP
    // Keep the resolution used in the preceding router-based comparison.
    s->set_framesize(s, FRAMESIZE_VGA);
#else
    s->set_framesize(s, FRAMESIZE_QVGA);
#endif
  }

#if defined(CAMERA_MODEL_M5STACK_WIDE) || defined(CAMERA_MODEL_M5STACK_ESP32CAM)
  s->set_vflip(s, 1);
  s->set_hmirror(s, 1);
#endif

#if defined(CAMERA_MODEL_ESP32S3_EYE)
  s->set_vflip(s, 1);
#endif

// Setup LED FLash if LED pin is defined in camera_pins.h
#if defined(LED_GPIO_NUM)
  setupLedFlash();
#endif

#ifdef TEST_CAMERA_SOFTAP
  WiFi.mode(WIFI_AP);
  if (!WiFi.softAPConfig(IPAddress(192, 168, 4, 1), IPAddress(192, 168, 4, 1), IPAddress(255, 255, 255, 0)) ||
      !WiFi.softAP(AP_SSID, AP_PASSWORD, 11, false, 2)) {
    Serial.println("TEST_ERROR hotspot failed");
    return;
  }
  WiFi.setSleep(false);
  Serial.printf("CAMERA_AP_READY ssid=%s ip=%s channel=11\n", AP_SSID, WiFi.softAPIP().toString().c_str());
#else
  Preferences prefs;
  prefs.begin("stream", true);
  JsonDocument networks;
  deserializeJson(networks, prefs.getString("nets", "[]"));
  for (JsonObjectConst network : networks.as<JsonArrayConst>()) {
    if (String(network["s"] | "") == "Server") {
      savedSsid = network["s"].as<String>();
      savedPassword = network["p"].as<String>();
      break;
    }
  }
  if (!savedSsid.length()) {
    savedSsid = prefs.getString("ssid", "");
    savedPassword = prefs.getString("pass", "");
  }
  prefs.end();
  if (!savedSsid.length()) {
    Serial.println("TEST_ERROR no saved WiFi; NVS unchanged");
    return;
  }
  WiFi.begin(savedSsid.c_str(), savedPassword.c_str());
  WiFi.setSleep(false);

  Serial.print("WiFi connecting");
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }
  Serial.println("");
  Serial.println("WiFi connected");
#endif

  startCameraServer();
#ifdef TEST_CAMERA_DIAG
  diagBegin();
#endif

  Serial.printf("TEMPLATE_READY mac=%s sensor=0x%x psram=%u\n", WiFi.macAddress().c_str(), s->id.PID, ESP.getPsramSize());
  Serial.print("Camera Ready! Use 'http://");
#ifdef TEST_CAMERA_SOFTAP
  Serial.print(WiFi.softAPIP());
#else
  Serial.print(WiFi.localIP());
#endif
  Serial.println("' to connect");
}

void loop() {
#ifdef TEST_CAMERA_DIAG
  diagLoop();
#else
  // Do nothing. Everything is done in another task by the web server
  delay(10000);
#endif
}
