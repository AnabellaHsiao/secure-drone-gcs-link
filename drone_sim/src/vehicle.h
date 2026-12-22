// A very simple simulated multirotor. Flight behaviour is not part of the task: leave this file alone.
#pragma once

#include <cstdint>

#include "frame.h"

class Vehicle {
 public:
  // Applies a command. Returns the ACK result.
  frame::AckResult handle(const frame::Cmd& cmd);

  // Advances the simulation by dt seconds.
  void step(double dt);

  frame::Mode mode() const { return mode_; }
  bool airborne() const;
  frame::Telem telem(uint8_t link_state) const;

 private:
  void move_towards(double tx, double ty, double tz, double dt);

  frame::Mode mode_ = frame::Mode::Disarmed;
  double x_ = 0, y_ = 0, z_ = 0, yaw_ = 0;
  double tx_ = 0, ty_ = 0, tz_ = 0;  // current target
  double battery_ = 100.0;
  uint32_t last_cmd_id_ = 0;
};
