#include "vehicle.h"

#include <algorithm>
#include <cmath>

using frame::AckResult;
using frame::Command;
using frame::Mode;

namespace {
constexpr double kHorizSpeed = 2.0;  // m/s
constexpr double kVertSpeed = 1.0;   // m/s
constexpr double kArrive = 0.05;     // m
constexpr double kPi = 3.14159265358979323846;

bool valid_alt(float z) { return std::isfinite(z) && z >= 0.5f && z <= 10.0f; }
}  // namespace

bool Vehicle::airborne() const {
  return mode_ == Mode::Takeoff || mode_ == Mode::Hold || mode_ == Mode::Goto || mode_ == Mode::Landing ||
         mode_ == Mode::Return;
}

AckResult Vehicle::handle(const frame::Cmd& cmd) {
  switch (static_cast<Command>(cmd.command)) {
    case Command::Arm:
      if (mode_ != Mode::Disarmed) return AckResult::RejectedState;
      mode_ = Mode::Armed;
      break;
    case Command::Takeoff:
      if (mode_ != Mode::Armed) return AckResult::RejectedState;
      if (!valid_alt(cmd.p3)) return AckResult::RejectedParam;
      tx_ = x_;
      ty_ = y_;
      tz_ = cmd.p3;
      mode_ = Mode::Takeoff;
      break;
    case Command::Goto:
      if (mode_ != Mode::Hold && mode_ != Mode::Goto) return AckResult::RejectedState;
      if (!std::isfinite(cmd.p1) || !std::isfinite(cmd.p2) || !valid_alt(cmd.p3) || std::fabs(cmd.p1) > 100 ||
          std::fabs(cmd.p2) > 100)
        return AckResult::RejectedParam;
      tx_ = cmd.p1;
      ty_ = cmd.p2;
      tz_ = cmd.p3;
      mode_ = Mode::Goto;
      break;
    case Command::Land:
      if (!airborne()) return AckResult::RejectedState;
      tx_ = x_;
      ty_ = y_;
      tz_ = 0;
      mode_ = Mode::Landing;
      break;
    case Command::Return:
      if (!airborne()) return AckResult::RejectedState;
      tx_ = 0;
      ty_ = 0;
      tz_ = z_;
      mode_ = Mode::Return;
      break;
    default:
      return AckResult::RejectedUnknown;
  }
  last_cmd_id_ = cmd.cmd_id;
  return AckResult::Accepted;
}

void Vehicle::move_towards(double tx, double ty, double tz, double dt) {
  double dx = tx - x_, dy = ty - y_, dz = tz - z_;
  double dh = std::sqrt(dx * dx + dy * dy);
  double step_h = kHorizSpeed * dt;
  if (dh > 1e-6) {
    yaw_ = std::fmod(std::atan2(dx, dy) * 180.0 / kPi + 360.0, 360.0);
    double k = dh <= step_h ? 1.0 : step_h / dh;
    x_ += dx * k;
    y_ += dy * k;
  }
  double step_v = kVertSpeed * dt;
  z_ += std::fabs(dz) <= step_v ? dz : (dz > 0 ? step_v : -step_v);
}

void Vehicle::step(double dt) {
  if (airborne()) battery_ = std::max(0.0, battery_ - 0.05 * dt);
  switch (mode_) {
    case Mode::Takeoff:
      move_towards(tx_, ty_, tz_, dt);
      if (std::fabs(z_ - tz_) < kArrive) mode_ = Mode::Hold;
      break;
    case Mode::Goto:
      move_towards(tx_, ty_, tz_, dt);
      if (std::fabs(x_ - tx_) < kArrive && std::fabs(y_ - ty_) < kArrive && std::fabs(z_ - tz_) < kArrive)
        mode_ = Mode::Hold;
      break;
    case Mode::Return:
      move_towards(tx_, ty_, tz_, dt);
      if (std::fabs(x_ - tx_) < kArrive && std::fabs(y_ - ty_) < kArrive) {
        tz_ = 0;
        mode_ = Mode::Landing;
      }
      break;
    case Mode::Landing:
      move_towards(tx_, ty_, 0, dt);
      if (z_ < 0.01) {
        z_ = 0;
        mode_ = Mode::Disarmed;
      }
      break;
    default:
      break;
  }
}

frame::Telem Vehicle::telem(uint8_t link_state) const {
  frame::Telem t{};
  t.x = static_cast<float>(x_);
  t.y = static_cast<float>(y_);
  t.z = static_cast<float>(z_);
  t.yaw = static_cast<float>(yaw_);
  t.battery = static_cast<uint8_t>(battery_ + 0.5);
  t.mode = static_cast<uint8_t>(mode_);
  t.link = link_state;
  t.flags = mode_ != Mode::Disarmed ? 1 : 0;
  t.last_cmd_id = last_cmd_id_;
  return t;
}
