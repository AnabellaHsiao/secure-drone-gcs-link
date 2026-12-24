#include "secure_link.h"

#include <arpa/inet.h>
#include <fcntl.h>
#include <netdb.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>
#include <netinet/tcp.h>
#include <openssl/err.h>
#include <openssl/ssl.h>
#include <openssl/x509v3.h>
#include <openssl/rand.h>
#include <cctype>
#include <cerrno>
#include <chrono>
#include <csignal>
#include <cstdio>
#include <cstring>
#include <string>
#include "ws_util.h"
//box for code with no name. Hence its only visible for secure_link.cpp, secure privacy 
namespace {
//constexpr: a fixed value, static 
//we wait at most 2 seconds when connecting
constexpr int kConnectTimeoutMs = 2000;
//max buffer size 64 KB
constexpr size_t kMaxRxBuffer = 64 * 1024;
//max websocket payload size 64 KB.
constexpr uint64_t kMaxWsPayload = 64 * 1024;
constexpr size_t kStampLen = 4;             // time stamp in front of every frame
constexpr size_t kMaxFrame = 16 + 256 + 2;  // header + max payload + CRC = 274
constexpr uint32_t kMaxCmdAgeMs = 500;      // drop commands older than this; below the GCS's 1 s timeout
constexpr uint8_t kTypeCmd = 0x02;          // frame type for commands (SPEC.md)

// The drone's own clock. Only the drone ever interprets it.
uint32_t now_ms() {
  using namespace std::chrono;
  return static_cast<uint32_t>(duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count());
}

/*Connects a TCP socket with a timeout, pass hostname(ip address) by const ref, 
Unsigned 16-bit integer port number port, and maximum amount of time (in milliseconds)
to wait on socket timeout
Returns the file descriptor fd or -1.
*/

int tcp_connect(const std::string& host, uint16_t port, int timeout_ms) {
  //{} means zero initialization in cpp
  addrinfo hints{};
  //ipv4 and 6
  hints.ai_family = AF_UNSPEC;
  //TCP socket instead of UDP for due to prioritization on reliability on connection
  hints.ai_socktype = SOCK_STREAM;
  //link list of dsn resolved ip addresses
  addrinfo* dns_ptr = nullptr;
  //If DNS lookup failed return -1
  if (getaddrinfo(host.c_str(), std::to_string(port).c_str(), &hints, &dns_ptr) != 0) return -1;
  int fd = -1;
   /*
    domain might contain multi ip addresses
    looping over ip addresses until we find the ip address that succeeds
    once we find a the ip address ai, ask kernel to create a socket an return the file descriptor fd
  
   */
  for (addrinfo* ai = dns_ptr; ai!=nullptr; ai = ai->ai_next) {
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
        if (err == 0) {
          rc = 0;
        } else {
          rc = -1;
        }
      } else {
        rc = -1;
      }
    }
    if (rc == 0) {
      // the socket stays non-blocking; we wait with poll()
      int no_delay = 1;  // send small messages at once, don't wait to fill a packet
      setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &no_delay, sizeof(no_delay));
#ifdef SO_NOSIGPIPE
      int one = 1;
      setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof(one));
#endif
      break;
    }
    ::close(fd);
    fd = -1;
  }
  freeaddrinfo(dns_ptr);
  return fd;
}

// After a TLS call returns <= 0: waits for the socket if TLS only needs more time.
bool wait_tls(SSL* ssl, int fd, int rc, int timeout_ms) {
  int err = SSL_get_error(ssl, rc);
  short events = 0;
  if (err == SSL_ERROR_WANT_READ) {
    events = POLLIN;
  } else if (err == SSL_ERROR_WANT_WRITE) {
    events = POLLOUT;
  } else {
    return false;  // a real error
  }
  pollfd p{fd, events, 0};
  return poll(&p, 1, timeout_ms) == 1;
}

std::chrono::steady_clock::time_point deadline_in(int ms) {
  return std::chrono::steady_clock::now() + std::chrono::milliseconds(ms);
}

// Milliseconds remaining until the deadline (zero or less means time is up).
int ms_left(std::chrono::steady_clock::time_point deadline) {
  using namespace std::chrono;
  auto remaining = deadline - steady_clock::now();
  return static_cast<int>(duration_cast<milliseconds>(remaining).count());
}

// True if the server's reply accepts our WebSocket upgrade for this key.
bool upgrade_accepted(const std::string& headers, const std::string& key) {
  if (headers.compare(0, 12, "HTTP/1.1 101") != 0) return false;
  std::string lower = headers;  // header names are case-insensitive
  for (auto& c : lower) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
  const std::string name = "\r\nsec-websocket-accept:";
  size_t pos = lower.find(name);
  if (pos == std::string::npos) return false;
  size_t start = headers.find_first_not_of(' ', pos + name.size());
  if (start == std::string::npos) return false;
  size_t end = headers.find("\r\n", start);  // npos means "to the end"
  return headers.substr(start, end - start) == ws::accept_for_key(key);
}
}  // namespace

SecureLink::SecureLink(const LinkConfig& cfg) : cfg_(cfg) {
  std::signal(SIGPIPE, SIG_IGN);  // a dead connection must not kill the program
  if (!load_keys()) {
    std::fprintf(stderr, "SecureLink: cannot load keys from '%s'\n", cfg_.keys_dir.c_str());
    SSL_CTX_free(ctx_);
    ctx_ = nullptr;  // connect() will always fail: never fall back to plain
  }
}

// Runs once. Sets the TLS rules that every later connection follows.
bool SecureLink::load_keys() {
  const std::string ca = cfg_.keys_dir + "/ca.crt";
  const std::string cert = cfg_.keys_dir + "/cert.pem";
  const std::string key = cfg_.keys_dir + "/key.pem";
  //creates the TLS settings that every later connection uses.
  ctx_ = SSL_CTX_new(TLS_client_method());
  if (!ctx_) return false;
  //Defense on down grade attack
  if (SSL_CTX_set_min_proto_version(ctx_, TLS1_3_VERSION) != 1) return false;

  // Who we trust.
  if (SSL_CTX_load_verify_locations(ctx_, ca.c_str(), nullptr) != 1) return false;

  // Who we are.
  if (SSL_CTX_use_certificate_chain_file(ctx_, cert.c_str()) != 1) return false;
  if (SSL_CTX_use_PrivateKey_file(ctx_, key.c_str(), SSL_FILETYPE_PEM) != 1) return false;
  if (SSL_CTX_check_private_key(ctx_) != 1) return false;  // key matches our certificate

  // The GCS MUST prove who it is, on every connection.
  SSL_CTX_set_verify(ctx_, SSL_VERIFY_PEER, nullptr);
  return true;
}

SecureLink::~SecureLink() {
  close();
  SSL_CTX_free(ctx_);
}

bool SecureLink::handshake() {
  ssl_ = SSL_new(ctx_);
  //SSL_set_fd(ssl_, fd_) connect to correct socket
  if (!ssl_ || SSL_set_fd(ssl_, fd_) != 1) return false;
  // The certificate must be for the address we meant to reach.
  if (X509_VERIFY_PARAM_set1_ip_asc(SSL_get0_param(ssl_), cfg_.gcs_host.c_str()) != 1 &&
      SSL_set1_host(ssl_, cfg_.gcs_host.c_str()) != 1) {
    return false;
  }
  for (;;) {
    ERR_clear_error();
    int rc = SSL_connect(ssl_);
    if (rc == 1) return true;
    int left = ms_left(deadline_);
    if (left <= 0 || !wait_tls(ssl_, fd_, rc, left)) return false;
  }
}
/* Case: broken issue(handshake goes wrong), does not send msg to hsc and shuts down immediately*/
void SecureLink::fail() {
  SSL_free(ssl_);
  ssl_ = nullptr;
  if (fd_ >= 0) ::close(fd_);
  fd_ = -1;
  rx_.clear();
  state_ = LinkState::Reconnecting;
}
//Case: no hearbeat for more than 3 sec, destructor is down => we choose to close it
//send msg to gsc, voluntary closure
void SecureLink::close() {
  if (state_ == LinkState::Secure) {
    uint8_t code[2] = {0x03, 0xE8};  // 1000, normal closure
    send_ws(0x8, code, 2);
  }
  fail();
}

bool SecureLink::connect() {
  fail();  // start from a clean state
  if (!ctx_) return false;
  // One timer for TCP, TLS and the WebSocket upgrade together. With a timer each, a slow
  // or fake GCS could block the drone's loop for up to 6 s.
  deadline_ = deadline_in(kConnectTimeoutMs); 
  fd_ = tcp_connect(cfg_.gcs_host, cfg_.gcs_port, kConnectTimeoutMs);
  if (fd_ < 0) return false;

  if (!handshake()) {
    bool bad_certificate = ssl_ && SSL_get_verify_result(ssl_) != X509_V_OK;
    fail();
    if (bad_certificate) state_ = LinkState::Rejected;
    return false;
  }

  if (!upgrade_to_websocket()) return false;

  state_ = LinkState::Secure;
  return true;
}

// Sends the HTTP request that turns the TLS connection into a WebSocket.
bool SecureLink::upgrade_to_websocket() {
  uint8_t nonce[16];
  if (RAND_bytes(nonce, sizeof(nonce)) != 1) {
  fail();
  return false;
}
  const std::string key = ws::base64(nonce, sizeof(nonce));
  const std::string host = cfg_.gcs_host + ":" + std::to_string(cfg_.gcs_port);
  const std::string request = "GET /drone/" + std::to_string(cfg_.drone_id) + " HTTP/1.1\r\n" +
                              "Host: " + host + "\r\n" +
                              "Upgrade: websocket\r\n" +
                              "Connection: Upgrade\r\n" +
                              "Sec-WebSocket-Key: " + key + "\r\n" +
                              "Sec-WebSocket-Version: 13\r\n\r\n";
  if (!write_all(reinterpret_cast<const uint8_t*>(request.data()), request.size())) {
    fail();
    return false;
  }
  return read_upgrade_reply(key);
}

bool SecureLink::read_upgrade_reply(const std::string& key) {
  std::string reply;
  size_t header_end = std::string::npos;

  while (header_end == std::string::npos) {
    int left = ms_left(deadline_);
    if (left <= 0 || reply.size() > 8192) {
      fail();
      return false;
    }
    char buf[1024];
    ERR_clear_error();
    int n = SSL_read(ssl_, buf, sizeof(buf));
    if (n <= 0) {
      if (wait_tls(ssl_, fd_, n, left)) continue;
      // Only say Rejected if the GCS actually sent a refusal message (a TLS "alert").
      // Otherwise, it's just a lost connection.
      //ERR_GET_REASON(ERR_peek_error()) >= SSL_AD_REASON_OFFSET gives both lost connection and certificate rejection
      //we only want to reject when certificate is rejected not lost connection(reconnecting)
      bool refused = SSL_get_error(ssl_, n) == SSL_ERROR_SSL &&
               ERR_GET_REASON(ERR_peek_error()) >= SSL_AD_REASON_OFFSET;  // peer sent a TLS alert
      //fail() reaches the reconnecting state
      fail();
      if (refused) state_ = LinkState::Rejected;
      return false;
    }
    reply.append(buf, static_cast<size_t>(n));
    header_end = reply.find("\r\n\r\n");
  }

  if (!upgrade_accepted(reply.substr(0, header_end), key)) {
    fail();
    return false;
  }
  // Keep any bytes that arrived after the headers.
  rx_.assign(reply.begin() + static_cast<long>(header_end + 4), reply.end());
  return true;
}
//encrypts & writes data onto encrypted connection ssl
bool SecureLink::write_all(const uint8_t* data, size_t len) {
  while (len > 0) {
    ERR_clear_error();
    int n = SSL_write(ssl_, data, static_cast<int>(len));
    if (n <= 0) {
      if (wait_tls(ssl_, fd_, n, 200)) continue;
      return false;
    }
    data += n;
    len -= static_cast<size_t>(n);
  }
  return true;
}

bool SecureLink::send_ws(uint8_t opcode, const uint8_t* data, size_t len) {
  //No need to change this function, its for WebSocket 
 /* [WebSocket header][mask: 4 random bytes][stamp: 4 time bytes][frame]
 └──────── added by send_ws()------────────┘└── added by send() -----──┘*/
  if (!ssl_) return false;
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
  //[4][frame]
  uint8_t mask[4];
  if (RAND_bytes(mask, sizeof(mask)) != 1) return false;
  std::memcpy(hdr + h, mask, 4);
  h += 4;
  std::vector<uint8_t> out(hdr, hdr + h);
  out.reserve(h + len);
  for (size_t i = 0; i < len; ++i) out.push_back(data[i] ^ mask[i % 4]);
  return write_all(out.data(), out.size());
}

// Sends [our time, 4 bytes][frame].
bool SecureLink::send(const uint8_t* frame, size_t len) {
  if (state_ != LinkState::Secure) return false;

  // 1. What time is it on the drone's clock?
  const uint32_t t = now_ms();

  // 2. Start the message with that time, cut into 4 bytes
  std::vector<uint8_t> msg = {static_cast<uint8_t>(t), static_cast<uint8_t>(t >> 8),
                              static_cast<uint8_t>(t >> 16), static_cast<uint8_t>(t >> 24)};

  // 3. concatenate the timestamp with the frame 
  msg.insert(msg.end(), frame, frame + len);

  // 4. Send both together
  if (!send_ws(0x2, msg.data(), msg.size())) {
    fail();
    return false;
  }
  return true;
}

// bool SecureLink::receive(uint8_t* frame, size_t& len) {
//   if (state_ != LinkState::Secure) return false;
//   if (!read_available()) return false;
//   return next_message(frame, len);
// }
// Receives [our time, sent back by the GCS][frame]. Drops commands that are too old.
bool SecureLink::receive(uint8_t* frame, size_t& len) {
  if (state_ != LinkState::Secure) return false;
  if (!read_available()) return false;
  uint8_t msg[kStampLen + kMaxFrame];
  //inf loop
  for (;;) {
    // 1. Take the next message, if there is one
    size_t n = sizeof(msg);
    if (!next_message(msg, n)) return false;
    if (n < kStampLen + 4 || n - kStampLen > len) continue;  // too short or too big

    // 2. Put the 4 time bytes back together, and work out the age
    const uint8_t* body = msg + kStampLen;
    const uint32_t echo = msg[0] | (msg[1] << 8) | (msg[2] << 16) | (static_cast<uint32_t>(msg[3]) << 24);
    const uint32_t age = now_ms() - echo;

    // 3. An old command? Throw it away and look at the next message
    if (body[3] == kTypeCmd && age > kMaxCmdAgeMs) {
      std::fprintf(stderr, "SecureLink: dropped late command (%u ms old)\n", age);
      continue;
    }

    // 4. Fresh: give the flight code the frame, without the stamp
    len = n - kStampLen;
    std::memcpy(frame, body, len);
    return true;
  }
}

// Decrypts whatever has arrived into rx_. Returns false if the link broke.
bool SecureLink::read_available() {
  uint8_t buf[4096];
  for (;;) {
    ERR_clear_error();
    int n = SSL_read(ssl_, buf, sizeof(buf));
    if (n > 0) {
      rx_.insert(rx_.end(), buf, buf + n);
      if (rx_.size() > kMaxRxBuffer) { fail(); return false; }
      continue;
    }
    int err = SSL_get_error(ssl_, n);
    if (err == SSL_ERROR_WANT_READ || err == SSL_ERROR_WANT_WRITE) break;  // nothing more for now
    fail();  // closed, or the data failed TLS integrity checks
    return false;
  }

  return true;
}

// Takes the next binary message out of rx_, if a whole one is there.
bool SecureLink::next_message(uint8_t* frame, size_t& len) {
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
      case 0x9:  // ping, call fail() when we can't send
        if (!send_ws(0xA, payload, static_cast<size_t>(plen))) { fail(); return false; }
        break;
      default:  // text, pong: ignored
        break;
    }
    rx_.erase(rx_.begin(), rx_.begin() + static_cast<long>(h + plen));
    if (got) return true;
  }
}