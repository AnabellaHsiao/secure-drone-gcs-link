// drone_sim: a simulated drone that talks to the GCS through a Link.
//
//   drone_sim --id 1 --gcs 127.0.0.1:9443 [--keys keys/drone1] [--link plain|secure]
//
// The link is plain by default, and secure when --keys is given without --link.
//
// Flight code lives in src/. The network lives in link/. Only link/ is yours to change.
#include <chrono>
#include <csignal>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <thread>

#include "../link/link.h"
#include "frame.h"
#include "vehicle.h"

namespace {

using Clock = std::chrono::steady_clock;

constexpr int kTelemHz = 50;
constexpr double kHbPeriod = 1.0;
constexpr double kHbTimeout = 3.0;
constexpr double kRetryPeriod = 1.0;
constexpr int kMaxFramesPerTick = 64;

volatile std::sig_atomic_t g_stop = 0;
void on_signal(int) { g_stop = 1; }

const Clock::time_point g_start = Clock::now();
double now_s() { return std::chrono::duration<double>(Clock::now() - g_start).count(); }
uint32_t uptime_ms() { return static_cast<uint32_t>(now_s() * 1000.0); }

uint16_t g_id = 1;
void log(const char* fmt, ...) {
  std::fprintf(stdout, "[drone %u %8.3f] ", g_id, now_s());
  va_list ap;
  va_start(ap, fmt);
  std::vfprintf(stdout, fmt, ap);
  va_end(ap);
  std::fputc('\n', stdout);
  std::fflush(stdout);
}

const char* mode_name(frame::Mode m) {
  static const char* names[] = {"DISARMED", "ARMED", "TAKEOFF", "HOLD", "GOTO", "LANDING", "RETURN"};
  auto i = static_cast<size_t>(m);
  return i < 7 ? names[i] : "?";
}
const char* cmd_name(uint8_t c) {
  static const char* names[] = {"?", "ARM", "TAKEOFF", "GOTO", "LAND", "RETURN"};
  return c < 6 ? names[c] : "?";
}
const char* result_name(frame::AckResult r) {
  static const char* names[] = {"ACCEPTED", "REJECTED_STATE", "REJECTED_LINK", "REJECTED_UNKNOWN", "REJECTED_PARAM"};
  auto i = static_cast<size_t>(r);
  return i < 5 ? names[i] : "?";
}

void usage() {
  std::fprintf(stderr,
               "usage: drone_sim --id N [--gcs HOST:PORT] [--keys DIR] [--link plain|secure]\n"
               "  --id     drone id, 1 to 65535 (required)\n"
               "  --gcs    where to connect (default 127.0.0.1:8443)\n"
               "  --keys   folder with this drone's keys (passed to the link)\n"
               "  --link   which Link to use (default secure with --keys, plain without)\n");
}

class Sender {
 public:
  Sender(Link& link, uint16_t id) : link_(link), id_(id) {}
  void send(frame::Type t, const uint8_t* payload, uint16_t len) {
    uint8_t buf[frame::kMaxFrame];
    frame::Header h{t, id_, seq_++, uptime_ms(), len};
    size_t n = frame::encode(h, payload, buf, sizeof(buf));
    if (n) link_.send(buf, n);
  }

 private:
  Link& link_;
  uint16_t id_;
  uint32_t seq_ = 0;
};

}  // namespace

int main(int argc, char** argv) {
  LinkConfig cfg;
  std::string link_name;
  bool have_id = false;
  for (int i = 1; i < argc; ++i) {
    std::string a = argv[i];
    auto next = [&]() -> std::string {
      if (i + 1 >= argc) { usage(); std::exit(2); }
      return argv[++i];
    };
    if (a == "--id") {
      long v = std::strtol(next().c_str(), nullptr, 10);
      if (v < 1 || v > 65535) { usage(); return 2; }
      cfg.drone_id = static_cast<uint16_t>(v);
      have_id = true;
    } else if (a == "--gcs") {
      std::string v = next();
      size_t c = v.rfind(':');
      if (c == std::string::npos) { usage(); return 2; }
      cfg.gcs_host = v.substr(0, c);
      long p = std::strtol(v.substr(c + 1).c_str(), nullptr, 10);
      if (p < 1 || p > 65535) { usage(); return 2; }
      cfg.gcs_port = static_cast<uint16_t>(p);
    } else if (a == "--keys") {
      cfg.keys_dir = next();
    } else if (a == "--link") {
      link_name = next();
    } else {
      usage();
      return 2;
    }
  }
  if (!have_id) { usage(); return 2; }
  if (link_name.empty()) link_name = cfg.keys_dir.empty() ? "plain" : "secure";
  g_id = cfg.drone_id;

  std::signal(SIGINT, on_signal);
  std::signal(SIGTERM, on_signal);

  auto link = make_link(link_name, cfg);
  if (!link) {
    std::fprintf(stderr, "unknown link '%s'\n", link_name.c_str());
    return 2;
  }
  log("starting, link=%s, gcs=%s:%u", link_name.c_str(), cfg.gcs_host.c_str(), cfg.gcs_port);

  Vehicle vehicle;
  Sender out(*link, cfg.drone_id);
  LinkState last_state = link->state();
  double last_try = -kRetryPeriod, last_hb_rx = 0, last_hb_tx = 0;
  const auto tick = std::chrono::microseconds(1000000 / kTelemHz);
  auto next_tick = Clock::now();
  double last_step = now_s();

  while (!g_stop) {
    double t = now_s();
    LinkState st = link->state();
    bool up = st == LinkState::Secure || st == LinkState::Insecure;

    // Reconnect once a second while the link is down.
    if (!up && t - last_try >= kRetryPeriod) {
      last_try = t;
      // If connected, restart the heartbeat timer
      if (link->connect()) last_hb_rx = now_s();
      t = now_s();
      st = link->state();
      up = st == LinkState::Secure || st == LinkState::Insecure;
    }

    // Handle everything that has arrived.
    if (up) {
      uint8_t buf[frame::kMaxFrame];
      for (int k = 0; k < kMaxFramesPerTick; ++k) {
        size_t len = sizeof(buf);
        if (!link->receive(buf, len)) break;
        frame::Header h{};
        const uint8_t* p = nullptr;
        if (!frame::decode(buf, len, h, p) || h.drone_id != cfg.drone_id) continue;
        if (h.type == frame::Type::Hb) {
          last_hb_rx = now_s();
        } else if (h.type == frame::Type::Cmd) {
          frame::Cmd c{};
          if (!frame::get_cmd(p, h.len, c)) continue;
          LinkState s = link->state();
          frame::AckResult r = (s == LinkState::Secure || s == LinkState::Insecure) ? vehicle.handle(c)
                                                                                    : frame::AckResult::RejectedLink;
          log("CMD %u %s (%.1f, %.1f, %.1f) -> %s, mode %s", c.cmd_id, cmd_name(c.command), c.p1, c.p2, c.p3,
              result_name(r), mode_name(vehicle.mode()));
          uint8_t ap[frame::kAckSize];
          frame::put_ack({c.cmd_id, static_cast<uint8_t>(r), static_cast<uint8_t>(vehicle.mode())}, ap);
          out.send(frame::Type::Ack, ap, frame::kAckSize);
        }
      }
      st = link->state();
      up = st == LinkState::Secure || st == LinkState::Insecure;
      if (up && now_s() - last_hb_rx > kHbTimeout) {
        log("no heartbeat from GCS for %.0f s, dropping the link", kHbTimeout);
        link->close();
        last_try = now_s();  // wait a second before the first retry
      }
    }

    // Fly.
    double now = now_s();
    vehicle.step(now - last_step);
    last_step = now;

    // Report.
    st = link->state();
    up = st == LinkState::Secure || st == LinkState::Insecure;
    if (up) {
      uint8_t tp[frame::kTelemSize];
      frame::put_telem(vehicle.telem(static_cast<uint8_t>(st)), tp);
      out.send(frame::Type::Telem, tp, frame::kTelemSize);
      if (now - last_hb_tx >= kHbPeriod) {
        last_hb_tx = now;
        uint8_t hp[frame::kHbSize];
        frame::put_hb({static_cast<uint8_t>(vehicle.mode()), static_cast<uint8_t>(st)}, hp);
        out.send(frame::Type::Hb, hp, frame::kHbSize);
      }
    }

    st = link->state();
    if (st != last_state) {
      log("link %s -> %s", link_state_name(last_state), link_state_name(st));
      last_state = st;
    }

    next_tick += tick;
    auto now_tp = Clock::now();
    if (next_tick < now_tp) next_tick = now_tp;  // don't try to catch up after a stall
    std::this_thread::sleep_until(next_tick);
  }

  log("stopping");
  link->close();
  return 0;
}
