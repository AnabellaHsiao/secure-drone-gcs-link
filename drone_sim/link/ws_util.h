// Small helpers for the WebSocket opening handshake (RFC 6455). Not a security feature.
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>

namespace ws {

std::string base64(const uint8_t* data, size_t len);
void sha1(const uint8_t* data, size_t len, uint8_t out[20]);

// The Sec-WebSocket-Accept value a server must return for a given Sec-WebSocket-Key.
std::string accept_for_key(const std::string& key);

}  // namespace ws
