# Starter link specification

This is how the starter drone (`drone_sim`) and ground station (`gcs_sim`) talk today, over plain `ws://`, with no security.

You may change any of this, including the frame layout, as long as all four message types still work end to end and `mission_01.json` still flies.

## Transport

- The GCS is a WebSocket **server**. Each drone is a WebSocket **client** and connects to it.
- One frame is sent per WebSocket **binary** message. Text messages are ignored.
- Default ports: GCS `8443`, link proxy (`netem.sh`) `9443`, proxy control `9444`.

## Frame layout

All multi-byte fields are little-endian.

| Offset   | Size  | Field       | Notes |
|----------|-------|-------------|-------|
| 0        | 2     | `MAGIC`     | `0x42 0x57` (`"BW"`) |
| 2        | 1     | `VER`       | `1` |
| 3        | 1     | `TYPE`      | see message types |
| 4        | 2     | `DRONE_ID`  | the drone this frame is from or for |
| 6        | 4     | `SEQ`       | sender's frame counter, +1 per frame sent, starts at 0 when the process starts |
| 10       | 4     | `UPTIME_MS` | sender's milliseconds since its process started |
| 14       | 2     | `LEN`       | payload length in bytes, at most 256 |
| 16       | `LEN` | `PAYLOAD`   | depends on `TYPE` |
| 16+`LEN` | 2     | `CRC`       | CRC-16/CCITT-FALSE over bytes 2 to 15+`LEN` (`VER` through end of `PAYLOAD`) |

CRC-16/CCITT-FALSE: polynomial `0x1021`, initial value `0xFFFF`, no reflection, no final XOR. Check value for the ASCII string `123456789` is `0x29B1`.

A receiver drops any frame with the wrong magic, wrong version, a `LEN` that doesn't match the message size, an unknown type or a bad CRC.

## Message types

| Type | Name    | Direction           | Rate         | Payload size |
|------|---------|---------------------|--------------|--------------|
| 0x01 | `TELEM` | drone → GCS         | 50 Hz        | 24 bytes |
| 0x02 | `CMD`   | GCS → drone         | on demand    | 20 bytes |
| 0x03 | `ACK`   | drone → GCS         | one per CMD  | 8 bytes |
| 0x04 | `HB`    | both ways           | 1 Hz         | 4 bytes |

### TELEM (24 bytes)

| Offset | Type | Field         | Notes |
|--------|------|---------------|-------|
| 0      | f32  | `x`           | metres east of home |
| 4      | f32  | `y`           | metres north of home |
| 8      | f32  | `z`           | metres above home |
| 12     | f32  | `yaw`         | degrees, 0 = north, clockwise |
| 16     | u8   | `battery`     | percent |
| 17     | u8   | `mode`        | see flight modes |
| 18     | u8   | `link`        | link state as the drone sees it |
| 19     | u8   | `flags`       | bit 0 = armed |
| 20     | u32  | `last_cmd_id` | `cmd_id` of the last command the drone accepted |

### CMD (20 bytes)

| Offset | Type | Field      | Notes |
|--------|------|------------|-------|
| 0      | u32  | `cmd_id`   | chosen by the GCS, +1 per command |
| 4      | u8   | `command`  | see commands |
| 5      | 3 B  | reserved   | zero |
| 8      | f32  | `p1`       | |
| 12     | f32  | `p2`       | |
| 16     | f32  | `p3`       | |

| Code | Command   | Parameters | Accepted when |
|------|-----------|------------|---------------|
| 1    | `ARM`     | none | `DISARMED` |
| 2    | `TAKEOFF` | `p3` = altitude in metres (0.5 to 10) | `ARMED` |
| 3    | `GOTO`    | `p1, p2, p3` = x, y, z in metres (z from 0.5 to 10) | `HOLD` or `GOTO` |
| 4    | `LAND`    | none | in the air |
| 5    | `RETURN`  | none; flies home at current altitude, then lands | in the air |

### ACK (8 bytes)

| Offset | Type | Field     | Notes |
|--------|------|-----------|-------|
| 0      | u32  | `cmd_id`  | the command being answered |
| 4      | u8   | `result`  | 0 `ACCEPTED`, 1 `REJECTED_STATE`, 2 `REJECTED_LINK`, 3 `REJECTED_UNKNOWN`, 4 `REJECTED_PARAM` |
| 5      | u8   | `mode`    | flight mode after handling the command |
| 6      | u16  | reserved  | zero |

### HB (4 bytes)

| Offset | Type | Field    | Notes |
|--------|------|----------|-------|
| 0      | u8   | `mode`   | sender's flight mode (the GCS sends 0) |
| 1      | u8   | `link`   | sender's link state |
| 2      | u16  | reserved | zero |

## Enumerations

Flight modes: 0 `DISARMED`, 1 `ARMED`, 2 `TAKEOFF`, 3 `HOLD`, 4 `GOTO`, 5 `LANDING`, 6 `RETURN`.

Link states: 0 `SECURE`, 1 `RECONNECTING`, 2 `REJECTED` (states 00, 01 and 02 in the brief), 3 `INSECURE`.

`INSECURE` exists only so the starter `PlainLink` can fly. A secure link should never report it.

## Timing rules

- Link lost: 3 seconds without a heartbeat from the other side.
- The drone retries the connection once per second while the link is lost.
- The GCS waits 1 second for an `ACK`. After that it treats the command as **abandoned**.
- When the link drops, the starter drone keeps flying its last instruction. Failsafe behaviour is out of scope for this task.
