// The link between this drone and the ground control station (GCS).
//
// This folder is yours. The starter ships PlainLink (plain ws://, no security).
// Your job is to write SecureLink and switch the drone to it with --link secure.
// The rest of drone_sim only talks to the network through this interface.
#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>

// Numbered as in the brief: states 00, 01 and 02. Insecure is the starter's extra.
// Secure is 0, so a zero-initialised LinkState reads as Secure: always start from Reconnecting.
enum class LinkState : uint8_t {
  Secure = 0,        // connected, and the other side has proven who it is
  Reconnecting = 1,  // not connected right now; the drone calls connect() once a second
  Rejected = 2,      // the other side failed authentication
  Insecure = 3,      // connected without security. Only PlainLink may report this.
};

struct LinkConfig {
  uint16_t drone_id = 1;
  std::string gcs_host = "127.0.0.1";
  uint16_t gcs_port = 8443;
  std::string keys_dir;  // from --keys; PlainLink ignores it
};

class Link {
 public:
  virtual ~Link() = default;

  // Opens the connection (and, for a secure link, authenticates). Blocks for at most a few seconds.
  virtual bool connect() = 0;

  // Sends one frame. Returns false if the link is down.
  virtual bool send(const uint8_t* frame, size_t len) = 0;

  // Non-blocking. If a whole frame is waiting, copies it into frame and returns true.
  // On entry len is the buffer capacity; on return it is the frame length.
  virtual bool receive(uint8_t* frame, size_t& len) = 0;
  //children class assigns later on(secure_link)
  virtual LinkState state() const = 0;

  // Drops the connection. The drone calls this when it hears no heartbeat for 3 seconds.
  virtual void close() = 0;
};

// Returns nullptr for an unknown name. Add "secure" here.
std::unique_ptr<Link> make_link(const std::string& name, const LinkConfig& cfg);

const char* link_state_name(LinkState s);
