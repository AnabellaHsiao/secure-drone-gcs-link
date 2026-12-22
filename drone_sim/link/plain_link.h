// The starter link: a minimal WebSocket client over plain TCP. No encryption, no authentication.
#pragma once

#include <vector>

#include "link.h"

class PlainLink : public Link {
 public:
  explicit PlainLink(const LinkConfig& cfg) : cfg_(cfg) {}
  ~PlainLink() override { close(); }

  bool connect() override;
  bool send(const uint8_t* frame, size_t len) override;
  bool receive(uint8_t* frame, size_t& len) override;
  LinkState state() const override { return state_; }
  void close() override;

 private:
  bool write_all(const uint8_t* data, size_t len);
  bool send_ws(uint8_t opcode, const uint8_t* data, size_t len);
  void fail();

  LinkConfig cfg_;
  int fd_ = -1;
  LinkState state_ = LinkState::Reconnecting;
  std::vector<uint8_t> rx_;  // bytes received but not yet parsed
};
