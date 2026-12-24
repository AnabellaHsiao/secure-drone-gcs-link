// WebSocket client over TLS 1.3. The drone and the GCS both prove who they are with certificates.
#pragma once

#include <string>
#include <vector>
#include <chrono>
#include "link.h"

typedef struct ssl_ctx_st SSL_CTX;
typedef struct ssl_st SSL;

class SecureLink : public Link {
 public:
  explicit SecureLink(const LinkConfig& cfg);
  ~SecureLink() override;

  bool connect() override;
  bool send(const uint8_t* frame, size_t len) override;
  bool receive(uint8_t* frame, size_t& len) override;
  LinkState state() const override { return state_; }
  void close() override;

 private:
  bool write_all(const uint8_t* data, size_t len);
  bool send_ws(uint8_t opcode, const uint8_t* data, size_t len);
  void fail();
  bool load_keys();
  bool handshake();
  bool upgrade_to_websocket();
  bool read_upgrade_reply(const std::string& key);
  bool read_available();
  bool next_message(uint8_t* frame, size_t& len);

  LinkConfig cfg_;
  SSL_CTX* ctx_ = nullptr;
  SSL* ssl_ = nullptr;
  int fd_ = -1;
  LinkState state_ = LinkState::Reconnecting;
  std::chrono::steady_clock::time_point deadline_;  // when connect() must give up
  std::vector<uint8_t> rx_;  // bytes received but not yet parsed
};