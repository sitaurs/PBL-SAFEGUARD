#pragma once
#include <stdint.h>
#include <string.h>

namespace monitor {
constexpr uint32_t DEBOUNCE_MS = 40, HOLD_MS = 2000, MENU_TIMEOUT_MS = 20000;
constexpr uint32_t PORTAL_TIMEOUT_MS = 180000;
constexpr unsigned MAX_PAGES = 9;
enum class Press { None, Click, Hold };

// Also accepts timestamped GPIO edges captured while a short TCP connect runs.
class Button {
  bool raw_ = false, stable_ = false, held_ = false;
  uint32_t edgeAt_ = 0, downAt_ = 0;
 public:
  Press update(bool pressed, uint32_t now) {
    Press event = Press::None;
    if (raw_ != stable_ && uint32_t(now - edgeAt_) >= DEBOUNCE_MS) {
      stable_ = raw_;
      if (stable_) { downAt_ = edgeAt_ + DEBOUNCE_MS; held_ = false; }
      else if (!held_) event = Press::Click;
    }
    if (stable_ && !held_ && uint32_t(now - downAt_) >= HOLD_MS) {
      held_ = true;
      event = Press::Hold;
    }
    if (pressed != raw_) { raw_ = pressed; edgeAt_ = now; }
    return event;
  }
};

enum class Screen { Status, Menu, PickPage, EditAuto, DisplayInfo, NetworkInfo, Confirm, Portal };
enum class Action { None, Sync, OpenPortal, ClosePortal, Restart, SaveAuto };
enum Item { Pages, AutoMode, Display, Network, Setup, Sync, Restart, Exit, ItemCount };

struct PageMeta { char id[17] = {}; uint32_t ms = 5000; };
class UI {
  PageMeta pages_[MAX_PAGES];
 public:
  Screen screen = Screen::Status;
  unsigned count = 0, page = 0, choice = 0;
  Item item = Pages;
  bool automatic = true, editAuto = true, confirm = false;
  uint32_t activityAt = 0, pageAt = 0, portalAt = 0;

  const char *pageId() const { return count ? pages_[page].id : "none"; }
  void install(const PageMeta *pages, unsigned n, uint32_t now, bool newAlert) {
    char selected[17];
    strcpy(selected, pageId());
    bool first = count == 0, found = false;
    count = n > MAX_PAGES ? MAX_PAGES : n;
    unsigned selectedIndex = 0;
    for (unsigned i = 0; i < count; ++i) {
      pages_[i] = pages[i];
      if (!strcmp(selected, pages[i].id)) { selectedIndex = i; found = true; }
    }
    if (first || !found || selectedIndex != page || newAlert) pageAt = now;
    page = newAlert && automatic && screen == Screen::Status ? 0 : selectedIndex;
    if (choice > count) choice = count;
  }
  Action press(Press press, uint32_t now) {
    if (press == Press::None) return Action::None;
    activityAt = now;
    if (press == Press::Click) {
      switch (screen) {
        case Screen::Status:
          if (count) page = (page + 1) % count;
          automatic = false; pageAt = now; break;
        case Screen::Menu: item = Item((item + 1) % ItemCount); break;
        case Screen::PickPage: choice = (choice + 1) % (count + 1); break;
        case Screen::EditAuto: editAuto = !editAuto; break;
        case Screen::Confirm: confirm = !confirm; break;
        default: break;
      }
      return Action::None;
    }
    switch (screen) {
      case Screen::Status: screen = Screen::Menu; item = Pages; break;
      case Screen::Menu:
        switch (item) {
          case Pages: choice = page; screen = Screen::PickPage; break;
          case AutoMode: editAuto = automatic; screen = Screen::EditAuto; break;
          case Display: screen = Screen::DisplayInfo; break;
          case Network: screen = Screen::NetworkInfo; break;
          case Setup: screen = Screen::Portal; portalAt = now; return Action::OpenPortal;
          case Sync: return Action::Sync;
          case Restart: confirm = false; screen = Screen::Confirm; break;
          case Exit: screen = Screen::Status; pageAt = now; break;
          default: break;
        }
        break;
      case Screen::PickPage:
        if (choice < count) {
          page = choice; automatic = false; pageAt = now; screen = Screen::Status;
        } else screen = Screen::Menu;
        break;
      case Screen::EditAuto:
        automatic = editAuto; pageAt = now; screen = Screen::Menu; return Action::SaveAuto;
      case Screen::Confirm:
        screen = Screen::Menu;
        if (confirm) return Action::Restart;
        break;
      case Screen::DisplayInfo:
      case Screen::NetworkInfo: screen = Screen::Menu; break;
      case Screen::Portal: screen = Screen::Status; pageAt = now; return Action::ClosePortal;
    }
    return Action::None;
  }
  Action tick(uint32_t now, bool fresh) {
    if (screen == Screen::Portal) {
      if (uint32_t(now - portalAt) >= PORTAL_TIMEOUT_MS) {
        screen = Screen::Status; pageAt = now; return Action::ClosePortal;
      }
    } else if (screen != Screen::Status && uint32_t(now - activityAt) >= MENU_TIMEOUT_MS) {
      screen = Screen::Status; pageAt = now;  // unconfirmed edits are discarded
    } else if (screen == Screen::Status && automatic && fresh && count &&
               uint32_t(now - pageAt) >= pages_[page].ms) {
      page = (page + 1) % count; pageAt = now;
    }
    return Action::None;
  }
};
}  // namespace monitor
