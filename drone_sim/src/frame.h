// Frame encoding and decoding. See SPEC.md for the layout.
#pragma once

#include <cstddef>
#include <cstdint>

namespace frame {

constexpr uint8_t kMagic0 = 0x42;  // 'B'
constexpr uint8_t kMagic1 = 0x57;  // 'W'
constexpr uint8_t kVersion = 1;
constexpr size_t kHeaderSize = 16;
constexpr size_t kCrcSize = 2;
constexpr size_t kMaxPayload = 256;
constexpr size_t kMaxFrame = kHeaderSize + kMaxPayload + kCrcSize;

enum class Type : uint8_t { Telem = 0x01, Cmd = 0x02, Ack = 0x03, Hb = 0x04 };

enum class Mode : uint8_t { Disarmed = 0, Armed = 1, Takeoff = 2, Hold = 3, Goto = 4, Landing = 5, Return = 6 };

enum class Command : uint8_t { Arm = 1, Takeoff = 2, Goto = 3, Land = 4, Return = 5 };

enum class AckResult : uint8_t {
  Accepted = 0,
  RejectedState = 1,
  RejectedLink = 2,
  RejectedUnknown = 3,
  RejectedParam = 4,
};

struct Header {
  Type type;
  uint16_t drone_id;
  uint32_t seq;
  uint32_t uptime_ms;
  uint16_t len;
};

struct Telem {
  float x, y, z, yaw;
  uint8_t battery;
  uint8_t mode;
  uint8_t link;
  uint8_t flags;
  uint32_t last_cmd_id;
};
constexpr size_t kTelemSize = 24;

struct Cmd {
  uint32_t cmd_id;
  uint8_t command;
  float p1, p2, p3;
};
constexpr size_t kCmdSize = 20;

struct Ack {
  uint32_t cmd_id;
  uint8_t result;
  uint8_t mode;
};
constexpr size_t kAckSize = 8;

struct Hb {
  uint8_t mode;
  uint8_t link;
};
constexpr size_t kHbSize = 4;

uint16_t crc16_ccitt_false(const uint8_t* data, size_t len);

// Writes a whole frame into out (capacity cap). Returns the frame size, or 0 if it doesn't fit.
size_t encode(const Header& h, const uint8_t* payload, uint8_t* out, size_t cap);

// Checks magic, version, length and CRC. On success fills h and points payload into buf.
bool decode(const uint8_t* buf, size_t len, Header& h, const uint8_t*& payload);

void put_telem(const Telem& t, uint8_t* out);
void put_ack(const Ack& a, uint8_t* out);
void put_hb(const Hb& b, uint8_t* out);
bool get_cmd(const uint8_t* p, size_t len, Cmd& c);
bool get_hb(const uint8_t* p, size_t len, Hb& b);

}  // namespace frame
