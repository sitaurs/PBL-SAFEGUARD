#include "camera_diag.h"
#ifdef TEST_CAMERA_DIAG
#include <Arduino.h>
#include <WiFi.h>
#include "esp_wifi.h"
#include "esp_camera.h"
#include "esp_mac.h"
#include "board_config.h"
#include "driver/gpio.h"

static portMUX_TYPE lock = portMUX_INITIALIZER_UNLOCKED;
static uint32_t capN, sendN, capMax, sendMax, failures, stage, stageAt;
static uint64_t capUs, sendUs;
static bool streaming, localCapture, cameraOn = true;
static int8_t originalTx;
static uint8_t originalPhy;
static wifi_bandwidth_t originalBw;
static uint8_t originalChannel;
static wifi_second_chan_t originalSecondary;
static String line;
static gpio_drive_cap_t originalDrive;

// Change AP parameters while stopped: live CSA/width changes can be rejected
// while a station is associated. Serial stays connected during reassociation.
static esp_err_t radio(int8_t tx, uint8_t phy, wifi_bandwidth_t bw, uint8_t channel) {
  wifi_config_t config={};
  esp_err_t err=esp_wifi_get_config(WIFI_IF_AP,&config);
  if (err!=ESP_OK) return err;
  err=esp_wifi_stop();
  if (err!=ESP_OK) return err;
  config.ap.channel=channel;
  err=esp_wifi_set_protocol(WIFI_IF_AP,phy);
  if (err==ESP_OK) err=esp_wifi_set_bandwidth(WIFI_IF_AP,bw);
  if (err==ESP_OK) err=esp_wifi_set_config(WIFI_IF_AP,&config);
  esp_err_t started=esp_wifi_start();
  if (err==ESP_OK) err=started;
  if (err==ESP_OK) err=esp_wifi_set_max_tx_power(tx);
  return err;
}

void diagStream(bool active) {
  portENTER_CRITICAL(&lock);
  streaming = active;
  portEXIT_CRITICAL(&lock);
  diagStage(0);
}
void diagStage(unsigned value) {
  portENTER_CRITICAL(&lock);
  stage = value; stageAt = millis();
  portEXIT_CRITICAL(&lock);
}
void diagCapture(uint32_t us, bool ok) {
  portENTER_CRITICAL(&lock);
  capN++; capUs += us; capMax = max(capMax, us); if (!ok) failures++;
  portEXIT_CRITICAL(&lock);
}
void diagSend(uint32_t us, bool ok) {
  portENTER_CRITICAL(&lock);
  sendN++; sendUs += us; sendMax = max(sendMax, us); if (!ok) failures++;
  portEXIT_CRITICAL(&lock);
}
static void status() {
  uint32_t cn, sn, cm, sm, fail, st, busy; uint64_t cu, su; bool active;
  portENTER_CRITICAL(&lock);
  cn=capN; sn=sendN; cm=capMax; sm=sendMax; fail=failures;
  cu=capUs; su=sendUs; st=stage; busy=st ? millis()-stageAt : 0; active=streaming;
  portEXIT_CRITICAL(&lock);
  uint8_t channel=0, phy=0; wifi_second_chan_t secondary;
  int8_t tx=0; wifi_bandwidth_t bw=WIFI_BW_HT20; wifi_sta_list_t clients={};
  esp_wifi_get_channel(&channel, &secondary);
  esp_wifi_get_protocol(WIFI_IF_AP, &phy);
  esp_wifi_get_max_tx_power(&tx);
  esp_wifi_get_bandwidth(WIFI_IF_AP, &bw);
  esp_err_t stations = esp_wifi_ap_get_sta_list(&clients);
  gpio_drive_cap_t drive=GPIO_DRIVE_CAP_DEFAULT;
  gpio_get_drive_capability((gpio_num_t)XCLK_GPIO_NUM,&drive);
  sensor_t *sensor=cameraOn ? esp_camera_sensor_get() : nullptr;
  Serial.printf("DIAG_CLOCK {\"drive\":%u,\"default_drive\":%u,\"xclk_hz\":%u}\n",
    unsigned(drive),unsigned(originalDrive),unsigned(sensor ? sensor->xclk_freq_hz : 0));
  Serial.printf("DIAG {\"ms\":%lu,\"cap_n\":%lu,\"cap_us\":%llu,\"cap_max_us\":%lu,\"send_n\":%lu,\"send_us\":%llu,\"send_max_us\":%lu,\"failures\":%lu,\"stage\":%lu,\"busy_ms\":%lu,\"stream\":%s,\"local\":%s,\"camera\":%s,\"channel\":%u,\"phy\":%u,\"tx_qdbm\":%d,\"bw\":%u,\"clients\":%d,\"rssi\":%d,\"heap\":%u,\"reset_reason\":%u}\n",
    millis(),cn,cu,cm,sn,su,sm,fail,st,busy,active?"true":"false",localCapture?"true":"false",cameraOn?"true":"false",
    channel,phy,tx,unsigned(bw),stations==ESP_OK?clients.num:-1,
    stations==ESP_OK && clients.num ? clients.sta[0].rssi : 0,unsigned(ESP.getFreeHeap()),unsigned(esp_reset_reason()));
}
void diagApplyBootDrive() {
#ifdef TEST_CAMERA_XCLK_DRIVE
  static_assert(TEST_CAMERA_XCLK_DRIVE>=0 && TEST_CAMERA_XCLK_DRIVE<=2,"Invalid XCLK drive");
  esp_err_t err=gpio_set_drive_capability((gpio_num_t)XCLK_GPIO_NUM,(gpio_drive_cap_t)TEST_CAMERA_XCLK_DRIVE);
  gpio_drive_cap_t actual=GPIO_DRIVE_CAP_DEFAULT;
  gpio_get_drive_capability((gpio_num_t)XCLK_GPIO_NUM,&actual);
  Serial.printf("DIAG_BOOT_DRIVE requested=%u actual=%u error=%d\n",unsigned(TEST_CAMERA_XCLK_DRIVE),unsigned(actual),int(err));
#endif
}
void diagBegin() {
  gpio_get_drive_capability((gpio_num_t)XCLK_GPIO_NUM,&originalDrive);
  diagApplyBootDrive();
  esp_wifi_get_max_tx_power(&originalTx);
  esp_wifi_get_protocol(WIFI_IF_AP, &originalPhy);
  esp_wifi_get_bandwidth(WIFI_IF_AP, &originalBw);
  esp_wifi_get_channel(&originalChannel, &originalSecondary);
  uint8_t mac[6]; esp_read_mac(mac, ESP_MAC_WIFI_STA);
  Serial.printf("DIAG_READY version=2 mac=%02X:%02X:%02X:%02X:%02X:%02X default_tx=%d default_phy=%u default_bw=%u\n",
    mac[0],mac[1],mac[2],mac[3],mac[4],mac[5],originalTx,originalPhy,unsigned(originalBw));
  status();
}
static void command(String text) {
  text.trim();
  if (!text.startsWith("diag ")) return;
  String arg=text.substring(5); esp_err_t err=ESP_OK;
  if (arg=="status") { status(); return; }
  if (arg=="drive default" || arg=="drive 0" || arg=="drive 1" || arg=="drive 2") {
    int value=arg=="drive default" ? int(originalDrive) : arg.charAt(6)-'0';
    if (!cameraOn || localCapture || streaming) err=ESP_ERR_INVALID_STATE;
    else if (value<0 || value>int(originalDrive)) err=ESP_ERR_INVALID_ARG;
    else err=gpio_set_drive_capability((gpio_num_t)XCLK_GPIO_NUM,(gpio_drive_cap_t)value);
  } else if (arg=="local on") {
    if (streaming || !cameraOn) err=ESP_ERR_INVALID_STATE;
    else localCapture=true;
  } else if (arg=="local off") { localCapture=false;
  } else if (arg=="cameraoff" || arg=="cameraon") {
    if (streaming || localCapture) err=ESP_ERR_INVALID_STATE;
    else {
      bool enabled=arg=="cameraon";
      if (enabled!=cameraOn) {
        if (diagnosticCameraEnable(enabled)) cameraOn=enabled;
        else err=ESP_FAIL;
      }
    }
  } else if (arg=="reset") {
    err=radio(originalTx,originalPhy,originalBw,originalChannel);
  } else if (arg.startsWith("tx ")) {
    int value=arg.substring(3).toInt();
    err=(value>=8 && value<=originalTx) ? esp_wifi_set_max_tx_power(value) : ESP_ERR_INVALID_ARG;
  } else if (arg=="phy bg" || arg=="phy bgn") {
    int8_t tx; wifi_bandwidth_t bw; uint8_t ch; wifi_second_chan_t second;
    esp_wifi_get_max_tx_power(&tx); esp_wifi_get_bandwidth(WIFI_IF_AP,&bw); esp_wifi_get_channel(&ch,&second);
    err=radio(tx,WIFI_PROTOCOL_11B|WIFI_PROTOCOL_11G|(arg=="phy bgn"?WIFI_PROTOCOL_11N:0),bw,ch);
  } else if (arg=="bw20") {
    int8_t tx; uint8_t phy,ch; wifi_second_chan_t second;
    esp_wifi_get_max_tx_power(&tx); esp_wifi_get_protocol(WIFI_IF_AP,&phy); esp_wifi_get_channel(&ch,&second);
    err=radio(tx,phy,WIFI_BW_HT20,ch);
  } else if (arg.startsWith("channel ")) {
    int ch=arg.substring(8).toInt();
    int8_t tx; uint8_t phy; wifi_bandwidth_t bw;
    esp_wifi_get_max_tx_power(&tx); esp_wifi_get_protocol(WIFI_IF_AP,&phy); esp_wifi_get_bandwidth(WIFI_IF_AP,&bw);
    err=(ch==1 || ch==6 || ch==11) ? radio(tx,phy,bw,ch) : ESP_ERR_INVALID_ARG;
  } else err=ESP_ERR_INVALID_ARG;
  Serial.printf("DIAG_ACK {\"cmd\":\"%s\",\"error\":%d}\n",arg.c_str(),int(err));
  status();
}
void diagLoop() {
  while (Serial.available()) {
    char c=Serial.read();
    if (c=='\n') { command(line); line=""; }
    else if (c!='\r') {
      if (line.length()<80) line+=c;
      else line="";
    }
  }
  static uint32_t last;
  if (millis()-last>=1000) { last=millis(); status(); }
  if (localCapture && !streaming && cameraOn) {
    diagStage(1); uint32_t start=micros();
    camera_fb_t *fb=esp_camera_fb_get();
    diagCapture(micros()-start,fb!=nullptr);
    if (fb) esp_camera_fb_return(fb);
    diagStage(0);
  }
  delay(5);
}
#endif
