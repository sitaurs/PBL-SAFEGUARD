// Wiring test for a node's peripherals, camera not started:
//   relay on GPIO14 (active buzzer through NO), I2C OLED on SDA 41 / SCL 42,
//   push button on GPIO21 to GND (internal pull-up, LOW = pressed).
// At boot: I2C scan on 41/42 and, if nothing answers, on 42/41 (SDA and SCL
// swapped is the most common wiring mistake). Then it reports every button
// press with its duration, and shows the button state on the OLED.
//
// Serial 115200, one command per line:
//   low | high   set GPIO14
//   cycle        3 x (LOW 3 s, HIGH 3 s), then LOW
//   scan         I2C scan again on both pin orders
// Output lines start with "HWTEST ".
#include <Arduino.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <esp_system.h>

constexpr int RELAY_PIN = 14;
constexpr int SDA_PIN = 41;
constexpr int SCL_PIN = 42;
constexpr int BUTTON_PIN = 21;

Adafruit_SSD1306 oled(128, 64, &Wire, -1);
bool oledOk = false;
uint8_t oledAddr = 0;
int sdaPin = SDA_PIN, sclPin = SCL_PIN;
uint32_t presses = 0, lastPressMs = 0;

const char *resetName(esp_reset_reason_t r) {
  switch (r) {
    case ESP_RST_POWERON: return "poweron";
    case ESP_RST_EXT: return "external";
    case ESP_RST_SW: return "software";
    case ESP_RST_PANIC: return "panic";
    case ESP_RST_INT_WDT: return "int_wdt";
    case ESP_RST_TASK_WDT: return "task_wdt";
    case ESP_RST_WDT: return "wdt";
    case ESP_RST_BROWNOUT: return "BROWNOUT";
    case ESP_RST_USB: return "usb";
    default: return "other";
  }
}

void show(const char *line1, const char *line2) {
  if (!oledOk) return;
  oled.clearDisplay();
  oled.setTextColor(SSD1306_WHITE);
  oled.setTextSize(2);
  oled.setCursor(0, 0);
  oled.println(line1);
  oled.setTextSize(1);
  oled.setCursor(0, 28);
  oled.println(line2);
  oled.setCursor(0, 40);
  oled.printf("tombol: %s n=%lu", digitalRead(BUTTON_PIN) == LOW ? "DITEKAN" : "lepas", presses);
  oled.setCursor(0, 52);
  oled.printf("up %lus", millis() / 1000);
  oled.display();
}

// Scans one SDA/SCL order; returns the number of devices and notes an OLED address.
int scanPins(int sda, int scl) {
  Wire.end();
  Wire.begin(sda, scl, 100000);
  int found = 0;
  for (uint8_t a = 1; a < 127; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      Serial.printf("HWTEST i2c sda%d scl%d 0x%02X\n", sda, scl, a);
      found++;
      if (!oledAddr && (a == 0x3C || a == 0x3D)) {
        oledAddr = a;
        sdaPin = sda;
        sclPin = scl;
      }
    }
  }
  Serial.printf("HWTEST i2c_found sda%d scl%d %d\n", sda, scl, found);
  return found;
}

void scan() {
  oledAddr = 0;
  if (scanPins(SDA_PIN, SCL_PIN) == 0) scanPins(SCL_PIN, SDA_PIN);
  Wire.end();
  Wire.begin(sdaPin, sclPin, 100000);
  if (oledAddr) {
    oledOk = oled.begin(SSD1306_SWITCHCAPVCC, oledAddr);
    Serial.printf("HWTEST oled %s addr 0x%02X on sda%d scl%d%s\n", oledOk ? "ok" : "FAIL", oledAddr, sdaPin,
                  sclPin, sdaPin != SDA_PIN ? " (SDA/SCL TERTUKAR)" : "");
  } else {
    oledOk = false;
    Serial.println("HWTEST oled MISSING on 41/42 and 42/41");
  }
}

void setRelay(bool high) {
  digitalWrite(RELAY_PIN, high ? HIGH : LOW);
  Serial.printf("HWTEST relay %s\n", high ? "HIGH" : "LOW");
  show(high ? "GPIO14 HI" : "GPIO14 LO", "buzzer bunyi?");
}

void cycle() {
  for (int i = 1; i <= 3; i++) {
    setRelay(false);
    delay(3000);
    setRelay(true);
    delay(3000);
  }
  setRelay(false);
  Serial.println("HWTEST cycle_done");
}

void serviceButton() {
  static bool last = HIGH;
  static uint32_t changedAt = 0, downAt = 0;
  bool now = digitalRead(BUTTON_PIN);
  if (now != last && millis() - changedAt > 40) {  // 40 ms debounce
    changedAt = millis();
    last = now;
    if (now == LOW) {
      downAt = millis();
      Serial.println("HWTEST button down");
    } else {
      presses++;
      Serial.printf("HWTEST button up after %lu ms (press %lu)\n", millis() - downAt, presses);
    }
  }
}

void setup() {
  pinMode(RELAY_PIN, OUTPUT);
  digitalWrite(RELAY_PIN, LOW);  // buzzer quiet at boot (active-HIGH module)
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  Serial.begin(115200);
  delay(500);
  Serial.printf("HWTEST boot reset=%s button_idle=%s\n", resetName(esp_reset_reason()),
                digitalRead(BUTTON_PIN) == HIGH ? "HIGH(ok)" : "LOW(tertekan/korsleting?)");
  scan();
  show("HW TEST", "tekan tombol");
}

void loop() {
  serviceButton();
  static String line;
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c != '\n') {
      line += c;
      continue;
    }
    line.trim();
    if (line == "low") setRelay(false);
    else if (line == "high") setRelay(true);
    else if (line == "cycle") cycle();
    else if (line == "scan") scan();
    line = "";
  }
  static uint32_t last = 0;
  if (millis() - last > 300) {
    last = millis();
    show(digitalRead(RELAY_PIN) ? "GPIO14 HI" : "GPIO14 LO", "tekan tombol");
  }
  delay(2);
}
