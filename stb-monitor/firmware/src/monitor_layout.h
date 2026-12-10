#pragma once
#include <ArduinoJson.h>
#include <stdio.h>
#include <string.h>
#include "monitor_ui.h"

namespace monitor {
struct Row { char text[101] = {}; bool inverted = false, big = false; };
struct Page { char id[17] = {}; unsigned rowCount = 0; bool alert = false; Row rows[8]; };
struct Layout {
  bool valid = false, flip = false;
  uint8_t contrast = 160, sx = 0, sy = 0;
  uint32_t pollMs = 2000;
  unsigned count = 0;
  Page pages[MAX_PAGES];
};

// Zero-copy JSON parsing of a bounded buffer; only a fully validated response
// replaces the last good layout. Works with the already-deployed v2 endpoint.
inline bool decodeLayout(char *json, size_t size, Layout &out, PageMeta *meta, const char *&why) {
  JsonDocument doc;
  if (deserializeJson(doc, json, size, DeserializationOption::NestingLimit(6))) {
    why = "JSON tidak valid"; return false;
  }
  JsonArrayConst pages = doc["pages"].as<JsonArrayConst>();
  int poll = doc["poll_ms"] | 0, contrast = doc["contrast"] | -1;
  if ((doc["v"] | 0) != 2 || pages.size() < 1 || pages.size() > MAX_PAGES ||
      poll < 1000 || poll > 10000 || contrast < 0 || contrast > 255 || !doc["flip"].is<bool>()) {
    why = "Format OLED v2 salah"; return false;
  }
  JsonArrayConst shift = doc["shift"].as<JsonArrayConst>();
  if (shift.size() != 2 || !shift[0].is<int>() || !shift[1].is<int>() ||
      shift[0].as<int>() < 0 || shift[0].as<int>() > 1 ||
      shift[1].as<int>() < 0 || shift[1].as<int>() > 1) {
    why = "Geser OLED salah"; return false;
  }
  for (JsonObjectConst page : pages) {
    int ms = page["ms"] | 0;
    JsonArrayConst rows = page["rows"].as<JsonArrayConst>();
    if (ms < 1000 || ms > 60000 || rows.size() < 1 || rows.size() > 8) {
      why = "Halaman OLED salah"; return false;
    }
    unsigned used = 0;
    for (JsonObjectConst row : rows) {
      if (!row["t"].is<const char *>() || !row["inv"].is<bool>() || !row["big"].is<bool>() ||
          strlen(row["t"].as<const char *>()) > 100) {
        why = "Baris OLED salah"; return false;
      }
      used += row["big"].as<bool>() ? 2 : 1;
    }
    if (used > 8) { why = "Baris OLED melebihi layar"; return false; }
  }
  out.pollMs = poll; out.contrast = contrast; out.flip = doc["flip"].as<bool>();
  out.sx = shift[0].as<int>(); out.sy = shift[1].as<int>(); out.count = pages.size();
  unsigned p = 0;
  for (JsonObjectConst page : pages) {
    auto &dest = out.pages[p];
    dest.alert = page["alert"] | false;
    const char *id = page["id"] | "";
    if (*id) snprintf(dest.id, sizeof(dest.id), "%.16s", id);
    else if (dest.alert) strcpy(dest.id, "__alert__");
    else snprintf(dest.id, sizeof(dest.id), "page-%u", p - ((pages[0]["alert"] | false) ? 1 : 0));
    strcpy(meta[p].id, dest.id); meta[p].ms = page["ms"].as<uint32_t>();
    dest.rowCount = 0;
    for (JsonObjectConst row : page["rows"].as<JsonArrayConst>()) {
      Row &r = dest.rows[dest.rowCount++];
      strcpy(r.text, row["t"].as<const char *>());
      r.inverted = row["inv"].as<bool>(); r.big = row["big"].as<bool>();
    }
    ++p;
  }
  out.valid = true; why = "OK"; return true;
}
}  // namespace monitor
