#include "plain_link.h"

#include <arpa/inet.h>
#include <fcntl.h>
#include <netdb.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

#include <cctype>
#include <cerrno>
#include <chrono>
#include <cstring>
#include <random>
#include <string>

#include "ws_util.h"

#ifndef MSG_NOSIGNAL  // macOS: use SO_NOSIGPIPE instead
#define MSG_NOSIGNAL 0
#endif

namespace {
constexpr int kConnectTimeoutMs = 2000;
constexpr size_t kMaxRxBuffer = 64 * 1024;
constexpr uint64_t kMaxWsPayload = 64 * 1024;
/*Random  number generator that returns a reference(&) of type std::mt19937
the format std:: comes from cpp standard library, prevents naming confusion
std::random_device{} creates the source of randomness, adding () it returns one number, this is our seed
static std::mt19937 gen{} => standard formula for our generator, formulated incrementation
and return the nonce generator gen => modified to opnssl version for less predictability
*/
std::mt19937& rng() {
  static std::mt19937 gen{std::random_device{}()};
  return gen;
}

// Connects a TCP socket with a timeout. Returns the fd or -1.
int tcp_connect(const std::string& host, uint16_t port, int timeout_ms) {
  addrinfo hints{};
  hints.ai_family = AF_UNSPEC;
  hints.ai_socktype = SOCK_STREAM;
  addrinfo* res = nullptr;
  if (getaddrinfo(host.c_str(), std::to_string(port).c_str(), &hints, &res) != 0) return -1;
  int fd = -1;
  for (addrinfo* ai = res; ai; ai = ai->ai_next) {
    fd = socket(ai->ai_family, ai->ai_socktype, ai->ai_protocol);
    if (fd < 0) continue;
    int flags = fcntl(fd, F_GETFL, 0);
    fcntl(fd, F_SETFL, flags | O_NONBLOCK);
    int rc = ::connect(fd, ai->ai_addr, ai->ai_addrlen);
    if (rc != 0 && errno == EINPROGRESS) {
      pollfd p{fd, POLLOUT, 0};
      if (poll(&p, 1, timeout_ms) == 1) {
        int err = 0;
        socklen_t el = sizeof(err);
        getsockopt(fd, SOL_SOCKET, SO_ERROR, &err, &el);
        rc = err == 0 ? 0 : -1;
      } else {
        rc = -1;
      }
    }
    if (rc == 0) {
      fcntl(fd, F_SETFL, flags);  // back to blocking; reads use MSG_DONTWAIT
      timeval tv{0, 200 * 1000};
      setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
#ifdef SO_NOSIGPIPE
      int one = 1;
      setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof(one));
#endif
      break;
    }
    ::close(fd);
    fd = -1;
  }
  freeaddrinfo(res);
  return fd;
}
}  // namespace

void PlainLink::fail() {
  if (fd_ >= 0) ::close(fd_);
  fd_ = -1;
  rx_.clear();
  state_ = LinkState::Reconnecting;
}

void PlainLink::close() {
  if (fd_ >= 0) {
    uint8_t code[2] = {0x03, 0xE8};  // 1000, normal closure
    send_ws(0x8, code, 2);
  }
  fail();
}

bool PlainLink::connect() {
  fail();
  fd_ = tcp_connect(cfg_.gcs_host, cfg_.gcs_port, kConnectTimeoutMs);
  if (fd_ < 0) return false;

  uint8_t nonce[16];
  for (auto& b : nonce) b = static_cast<uint8_t>(rng()());
  std::string key = ws::base64(nonce, sizeof(nonce));
  std::string req = "GET /drone/" + std::to_string(cfg_.drone_id) + " HTTP/1.1\r\n" +
                    "Host: " + cfg_.gcs_host + ":" + std::to_string(cfg_.gcs_port) + "\r\n" +
                    "Upgrade: websocket\r\nConnection: Upgrade\r\n" + "Sec-WebSocket-Key: " + key + "\r\n" +
                    "Sec-WebSocket-Version: 13\r\n\r\n";
  if (!write_all(reinterpret_cast<const uint8_t*>(req.data()), req.size())) {
    fail();
    return false;
  }

  // Read the HTTP response headers.
  std::string resp;
  auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(kConnectTimeoutMs);
  size_t hdr_end = std::string::npos;
  while (hdr_end == std::string::npos) {
    int left = static_cast<int>(
        std::chrono::duration_cast<std::chrono::milliseconds>(deadline - std::chrono::steady_clock::now()).count());
    if (left <= 0) { fail(); return false; }
    pollfd p{fd_, POLLIN, 0};
    if (poll(&p, 1, left) != 1) { fail(); return false; }
    char buf[1024];
    ssize_t n = recv(fd_, buf, sizeof(buf), 0);
    if (n <= 0) { fail(); return false; }
    resp.append(buf, static_cast<size_t>(n));
    if (resp.size() > 8192) { fail(); return false; }
    hdr_end = resp.find("\r\n\r\n");
  }
  // Check the status line and the Sec-WebSocket-Accept header (header names are case-insensitive).
  std::string headers = resp.substr(0, hdr_end);
  bool ok_status = headers.compare(0, 12, "HTTP/1.1 101") == 0;
  bool ok_accept = false;
  std::string lower = headers;
  for (auto& c : lower) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
  size_t pos = lower.find("\r\nsec-websocket-accept:");
  if (pos != std::string::npos) {
    size_t vs = headers.find_first_not_of(' ', pos + 23);
    size_t ve = headers.find("\r\n", vs);
    ok_accept = vs != std::string::npos &&
                headers.substr(vs, ve == std::string::npos ? std::string::npos : ve - vs) == ws::accept_for_key(key);
  }
  if (!ok_status || !ok_accept) {
    fail();
    return false;
  }
  rx_.assign(resp.begin() + static_cast<long>(hdr_end + 4), resp.end());
  state_ = LinkState::Insecure;
  return true;
}

bool PlainLink::write_all(const uint8_t* data, size_t len) {
  while (len > 0) {
    ssize_t n = ::send(fd_, data, len, MSG_NOSIGNAL);
    if (n <= 0) return false;
    data += n;
    len -= static_cast<size_t>(n);
  }
  return true;
}

bool PlainLink::send_ws(uint8_t opcode, const uint8_t* data, size_t len) {
  if (fd_ < 0) return false;
  uint8_t hdr[14];
  size_t h = 0;
  hdr[h++] = static_cast<uint8_t>(0x80 | opcode);  // FIN + opcode
  if (len < 126) {
    hdr[h++] = static_cast<uint8_t>(0x80 | len);  // client frames are always masked
  } else if (len <= 0xFFFF) {
    hdr[h++] = 0x80 | 126;
    hdr[h++] = static_cast<uint8_t>(len >> 8);
    hdr[h++] = static_cast<uint8_t>(len);
  } else {
    return false;  // never needed for this protocol
  }
  uint8_t mask[4];
  for (auto& b : mask) b = static_cast<uint8_t>(rng()());
  std::memcpy(hdr + h, mask, 4);
  h += 4;
  std::vector<uint8_t> out(hdr, hdr + h);
  out.reserve(h + len);
  for (size_t i = 0; i < len; ++i) out.push_back(data[i] ^ mask[i % 4]);
  return write_all(out.data(), out.size());
}

bool PlainLink::send(const uint8_t* frame, size_t len) {
  if (state_ != LinkState::Insecure) return false;
  if (!send_ws(0x2, frame, len)) {
    fail();
    return false;
  }
  return true;
}

bool PlainLink::receive(uint8_t* frame, size_t& len) {
  if (fd_ < 0) return false;

  // Pull in whatever the socket has.
  uint8_t buf[4096];
  for (;;) {
    ssize_t n = recv(fd_, buf, sizeof(buf), MSG_DONTWAIT);
    if (n > 0) {
      rx_.insert(rx_.end(), buf, buf + n);
      if (rx_.size() > kMaxRxBuffer) { fail(); return false; }
      continue;
    }
    if (n == 0) { fail(); return false; }  // peer closed
    if (errno == EAGAIN || errno == EWOULDBLOCK) break;
    if (errno == EINTR) continue;
    fail();
    return false;
  }

  // Parse WebSocket frames until we find a binary message.
  for (;;) {
    if (rx_.size() < 2) return false;
    uint8_t b0 = rx_[0], b1 = rx_[1];
    bool fin = b0 & 0x80;
    uint8_t opcode = b0 & 0x0F;
    bool masked = b1 & 0x80;
    uint64_t plen = b1 & 0x7F;
    size_t h = 2;
    if (plen == 126) {
      if (rx_.size() < 4) return false;
      plen = (static_cast<uint64_t>(rx_[2]) << 8) | rx_[3];
      h = 4;
    } else if (plen == 127) {
      if (rx_.size() < 10) return false;
      plen = 0;
      for (int i = 0; i < 8; ++i) plen = (plen << 8) | rx_[2 + i];
      h = 10;
    }
    if (masked || !fin || plen > kMaxWsPayload) { fail(); return false; }  // servers must not mask; no fragments
    if (rx_.size() < h + plen) return false;

    const uint8_t* payload = rx_.data() + h;
    bool got = false;
    switch (opcode) {
      case 0x2:  // binary: one frame
        if (plen <= len) {
          std::memcpy(frame, payload, plen);
          len = static_cast<size_t>(plen);
          got = true;
        }
        break;
      case 0x8:  // close
        fail();
        return false;
      case 0x9:  // ping
        send_ws(0xA, payload, static_cast<size_t>(plen));
        break;
      default:  // text, pong: ignored
        break;
    }
    rx_.erase(rx_.begin(), rx_.begin() + static_cast<long>(h + plen));
    if (got) return true;
  }
}
