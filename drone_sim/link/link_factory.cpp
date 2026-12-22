#include "link.h"
#include "plain_link.h"
#include "secure_link.h"

std::unique_ptr<Link> make_link(const std::string& name, const LinkConfig& cfg) {
  if (name == "plain") return std::make_unique<PlainLink>(cfg);
  if (name == "secure") return std::make_unique<SecureLink>(cfg);
  return nullptr;
}

const char* link_state_name(LinkState s) {
  switch (s) {
    case LinkState::Insecure: return "INSECURE";
    case LinkState::Secure: return "SECURE";
    case LinkState::Reconnecting: return "RECONNECTING";
    case LinkState::Rejected: return "REJECTED";
  }
  return "?";
}
