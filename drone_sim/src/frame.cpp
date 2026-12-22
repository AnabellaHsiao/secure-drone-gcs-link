#include "frame.h"

#include <cstring>

namespace frame {
namespace {

void put_u16(uint8_t* p, uint16_t v) {
  p[0] = static_cast<uint8_t>(v);
  p[1] = static_cast<uint8_t>(v >> 8);
}
void put_u32(uint8_t* p, uint32_t v) {
  for (int i = 0; i < 4; ++i) p[i] = static_cast<uint8_t>(v >> (8 * i));
}
void put_f32(uint8_t* p, float f) {
  uint32_t v;
  std::memcpy(&v, &f, 4);
  put_u32(p, v);
}
uint16_t get_u16(const uint8_t* p) { return static_cast<uint16_t>(p[0] | (p[1] << 8)); }
uint32_t get_u32(const uint8_t* p) {
  return static_cast<uint32_t>(p[0]) | (static_cast<uint32_t>(p[1]) << 8) | (static_cast<uint32_t>(p[2]) << 16) |
         (static_cast<uint32_t>(p[3]) << 24);
}
float get_f32(const uint8_t* p) {
  uint32_t v = get_u32(p);
  float f;
  std::memcpy(&f, &v, 4);
  return f;
}

size_t expected_len(Type t) {
  switch (t) {
    case Type::Telem: return kTelemSize;
    case Type::Cmd: return kCmdSize;
    case Type::Ack: return kAckSize;
    case Type::Hb: return kHbSize;
  }
  return 0;
}

}  // namespace

uint16_t crc16_ccitt_false(const uint8_t* data, size_t len) {
  uint16_t crc = 0xFFFF;
  for (size_t i = 0; i < len; ++i) {
    crc ^= static_cast<uint16_t>(data[i]) << 8;
    for (int b = 0; b < 8; ++b) crc = (crc & 0x8000) ? static_cast<uint16_t>((crc << 1) ^ 0x1021) : static_cast<uint16_t>(crc << 1);
  }
  return crc;
}

size_t encode(const Header& h, const uint8_t* payload, uint8_t* out, size_t cap) {
  size_t total = kHeaderSize + h.len + kCrcSize;
  if (h.len > kMaxPayload || total > cap) return 0;
  out[0] = kMagic0;
  out[1] = kMagic1;
  out[2] = kVersion;
  out[3] = static_cast<uint8_t>(h.type);
  put_u16(out + 4, h.drone_id);
  put_u32(out + 6, h.seq);
  put_u32(out + 10, h.uptime_ms);
  put_u16(out + 14, h.len);
  if (h.len) std::memcpy(out + kHeaderSize, payload, h.len);
  put_u16(out + kHeaderSize + h.len, crc16_ccitt_false(out + 2, kHeaderSize - 2 + h.len));
  return total;
}

bool decode(const uint8_t* buf, size_t len, Header& h, const uint8_t*& payload) {
  if (len < kHeaderSize + kCrcSize) return false;
  if (buf[0] != kMagic0 || buf[1] != kMagic1 || buf[2] != kVersion) return false;
  uint16_t plen = get_u16(buf + 14);
  if (plen > kMaxPayload || len != kHeaderSize + plen + kCrcSize) return false;
  Type t = static_cast<Type>(buf[3]);
  size_t want = expected_len(t);
  if (want == 0 || want != plen) return false;
  if (crc16_ccitt_false(buf + 2, kHeaderSize - 2 + plen) != get_u16(buf + kHeaderSize + plen)) return false;
  h.type = t;
  h.drone_id = get_u16(buf + 4);
  h.seq = get_u32(buf + 6);
  h.uptime_ms = get_u32(buf + 10);
  h.len = plen;
  payload = buf + kHeaderSize;
  return true;
}

void put_telem(const Telem& t, uint8_t* out) {
  put_f32(out + 0, t.x);
  put_f32(out + 4, t.y);
  put_f32(out + 8, t.z);
  put_f32(out + 12, t.yaw);
  out[16] = t.battery;
  out[17] = t.mode;
  out[18] = t.link;
  out[19] = t.flags;
  put_u32(out + 20, t.last_cmd_id);
}

void put_ack(const Ack& a, uint8_t* out) {
  put_u32(out, a.cmd_id);
  out[4] = a.result;
  out[5] = a.mode;
  out[6] = 0;
  out[7] = 0;
}

void put_hb(const Hb& b, uint8_t* out) {
  out[0] = b.mode;
  out[1] = b.link;
  out[2] = 0;
  out[3] = 0;
}

bool get_cmd(const uint8_t* p, size_t len, Cmd& c) {
  if (len != kCmdSize) return false;
  c.cmd_id = get_u32(p);
  c.command = p[4];
  c.p1 = get_f32(p + 8);
  c.p2 = get_f32(p + 12);
  c.p3 = get_f32(p + 16);
  return true;
}

bool get_hb(const uint8_t* p, size_t len, Hb& b) {
  if (len != kHbSize) return false;
  b.mode = p[0];
  b.link = p[1];
  return true;
}

}  // namespace frame
