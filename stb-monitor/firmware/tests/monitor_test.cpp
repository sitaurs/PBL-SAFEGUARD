#include <assert.h>
#include <fstream>
#include <iostream>
#include <iterator>
#include <string>
#include <vector>
#include "monitor_layout.h"
using namespace monitor;

void buttons() {
  Button b;
  assert(b.update(true, 100) == Press::None);
  assert(b.update(false, 110) == Press::None); // switch bounce is rejected
  assert(b.update(false, 200) == Press::None);
  assert(b.update(true, 300) == Press::None);
  assert(b.update(true, 340) == Press::None);
  assert(b.update(false, 450) == Press::None);
  assert(b.update(false, 490) == Press::Click);
  assert(b.update(false, 500) == Press::None);
  b = Button();
  b.update(true, 100); b.update(true, 140);
  assert(b.update(true, 2139) == Press::None);
  assert(b.update(true, 2140) == Press::Hold);
  assert(b.update(true, 8000) == Press::None); // hold fires once, not repeatedly
  b.update(false, 8100);
  assert(b.update(false, 8140) == Press::None); // no short press after hold
  b = Button();
  // Both edges can be queued during a TCP dial. Their timestamps preserve a click.
  b.update(true, 100); b.update(false, 180);
  assert(b.update(false, 250) == Press::Click);
  b = Button();
  uint32_t nearWrap = UINT32_MAX - 100;
  b.update(true, nearWrap); b.update(true, nearWrap + 40);
  assert(b.update(true, nearWrap + 2040) == Press::Hold);
  b.update(false, nearWrap + 2100);
  assert(b.update(false, nearWrap + 2140) == Press::None);
}

void navigation() {
  UI u;
  PageMeta pages[3] = {{"stb", 1000}, {"cams", 6000}, {"net", 5000}};
  u.install(pages, 3, 10000, false);
  assert(u.page == 0 && u.pageAt == 10000);
  u.tick(10999, true); assert(u.page == 0);
  u.install(pages, 3, 10999, false); // polling must not reset the page timer
  u.tick(11000, true); assert(u.page == 1);
  u.tick(17000, false); assert(u.page == 1); // freeze on stale data
  u.press(Press::Click, 18000); assert(u.page == 2 && !u.automatic);
  u.tick(90000, true); assert(u.page == 2);
  u.press(Press::Hold, 90000); assert(u.screen == Screen::Menu && u.item == Pages);
  u.press(Press::Hold, 92000); assert(u.screen == Screen::PickPage && u.choice == 2);
  u.press(Press::Click, 93000); assert(u.choice == 3); // explicit back entry
  u.press(Press::Hold, 95000); assert(u.screen == Screen::Menu);
  u.press(Press::Click, 96000); assert(u.item == AutoMode);
  u.press(Press::Hold, 98000); assert(u.screen == Screen::EditAuto && !u.editAuto);
  u.press(Press::Click, 99000); assert(u.editAuto);
  u.tick(119000, true); assert(u.screen == Screen::Status && !u.automatic); // discard edit
  u.press(Press::Hold, 120000); u.press(Press::Click, 121000); u.press(Press::Hold, 123000);
  u.press(Press::Click, 124000);
  assert(u.press(Press::Hold, 126000) == Action::SaveAuto && u.automatic);
  u.item = Restart;
  u.press(Press::Hold, 128000); assert(u.screen == Screen::Confirm && !u.confirm);
  assert(u.press(Press::Hold, 130000) == Action::None && u.screen == Screen::Menu);
  u.press(Press::Hold, 132000); u.press(Press::Click, 133000);
  assert(u.press(Press::Hold, 135000) == Action::Restart);
  u.screen = Screen::Menu; u.item = Setup;
  assert(u.press(Press::Hold, 140000) == Action::OpenPortal);
  assert(u.tick(140000 + PORTAL_TIMEOUT_MS - 1, true) == Action::None);
  assert(u.tick(140000 + PORTAL_TIMEOUT_MS, true) == Action::ClosePortal);
  assert(u.screen == Screen::Status);
  u.automatic = false; u.page = 1;
  PageMeta reordered[3] = {{"net", 5000}, {"stb", 1000}, {"cams", 6000}};
  u.install(reordered, 3, 400000, false);
  assert(u.page == 2 && !strcmp(u.pageId(), "cams"));
  u.install(pages, 1, 401000, false); assert(u.page == 0 && !strcmp(u.pageId(), "stb"));
  u.automatic = true;
  PageMeta alert[2] = {{"__alert__", 4000}, {"stb", 1000}};
  u.install(alert, 2, 402000, true); assert(u.page == 0);
  // Same alert returned on each fetch must not pin automatic navigation forever.
  u.install(alert, 2, 405000, false);
  u.tick(406000, true); assert(u.page == 1);
  u.pageAt = UINT32_MAX - 500;
  u.tick(499, true); assert(u.page == 0); // page timing survives millis rollover
  u.screen = Screen::Menu; u.item = Exit;
  u.press(Press::Click, 1000); assert(u.item == Pages);
}

void payload(const char *filename) {
  std::ifstream f(filename);
  assert(f.good());
  std::string data((std::istreambuf_iterator<char>(f)), {});
  assert(data.size() <= 12288);
  std::vector<char> bytes(data.begin(), data.end()); bytes.push_back(0);
  Layout layout;
  PageMeta meta[MAX_PAGES];
  const char *why = nullptr;
  assert(decodeLayout(bytes.data(), data.size(), layout, meta, why));
  assert(layout.valid && layout.count > 0 && layout.count <= 9);
  UI u; u.install(meta, layout.count, 100, layout.pages[0].alert);
  for (unsigned i = 0; i < layout.count; ++i) {
    assert(layout.pages[i].rowCount > 0);
    assert(strlen(layout.pages[i].id) > 0);
    unsigned used = 0;
    for (unsigned k = 0; k < layout.pages[i].rowCount; ++k)
      used += layout.pages[i].rows[k].big ? 2 : 1;
    assert(used <= 8);
  }
  // A bad fetch must preserve the last valid image/settings, rather than partly installing it.
  unsigned count = layout.count; uint8_t contrast = layout.contrast;
  char invalid[] = "{\"v\":2,\"poll_ms\":2000,\"contrast\":1,\"flip\":false,\"shift\":[0,0],\"pages\":[{\"ms\":1000,\"rows\":[{\"t\":\"bad\",\"inv\":false,\"big\":true},{\"t\":\"bad\",\"inv\":false,\"big\":true},{\"t\":\"bad\",\"inv\":false,\"big\":true},{\"t\":\"bad\",\"inv\":false,\"big\":true},{\"t\":\"bad\",\"inv\":false,\"big\":true}]}]}";
  assert(!decodeLayout(invalid, sizeof(invalid) - 1, layout, meta, why));
  assert(layout.count == count && layout.contrast == contrast);
  char old[] = "{\"host\":\"stb\"}";
  assert(!decodeLayout(old, sizeof(old) - 1, layout, meta, why));
  std::cout << "PASS SGSM payload " << filename << " (" << data.size() << " bytes)\n";
}
int main(int argc, char **argv) {
  buttons(); std::cout << "PASS debounce, clicks, hold, queued edges, rollover\n";
  navigation(); std::cout << "PASS page/menu/edit/confirm/timeout/SGSM timing\n";
  assert(argc > 1);
  for (int i = 1; i < argc; ++i) payload(argv[i]);
}
