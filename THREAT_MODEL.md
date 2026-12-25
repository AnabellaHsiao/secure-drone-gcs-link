# Threat model

## 1. What are we protecting?

**Commands, from the GCS to the drone**

- If someone reads them: they know where the drone is heading, and when it takes off, lands or returns.
- If someone changes or fakes them: the drone listens to the fake command and executes it. It could fly into people or equipment.

**Telemetry, from the drone to the GCS**

- If someone reads it: they know where the drone is and how it behaves on each command. The path also gives away the building layout.
- If someone changes or fakes it: it gives incorrect coordinates. The operator could then send a real command that crashes the drone.

Both are important. If either one breaks, it can harm the drone, privacy and the surroundings. But commands matter more, because the drone executes a fake command right away. With fake telemetry, the attacker still has to trick the operator.

## 2. Who might attack, and what do they have?

**Someone on the same Wi-Fi**

- Has: can see, change, resend and delay traffic. No keys.
- Could try to: sniff, tamper, replay, delay commands, or act as a rogue GCS.

**Someone who finds a lost drone**

- Has: the drone, with its certificate and private key on it.
- Could try to: do everything above, plus connect as that drone and send fake telemetry. They can't act as another drone or as the GCS.

**Someone who gets into the GCS laptop**

- Has: the GCS certificate and private key. In our setup, the CA private key is on this laptop too.
- Could try to: command and move all the drones. With the CA key, they can also sign certificates for fake drones or a fake GCS.

## 3. What stops each attack?

| Attack | What stops it | Test |
| --- | --- | --- |
| Sniffing | TLS 1.3 encryption | `sniff.py` |
| Tampering | TLS tamper check on every record | `tamper.py` |
| Replay, same connection | TLS record counter | `replay.py` |
| Replay, after a reconnect | New session keys for every connection | `replay.py` |
| Delayed command | The drone drops commands older than 500 ms | `mission_01` |
| Rogue GCS with its own CA | Certificate not signed by our CA | `rogue_gcs.py` |
| Rogue GCS with a stolen drone's keys | Certificate only valid for a drone | `rogue_gcs.py` |
| Drone 2 claims to be drone 1 | Frame ID must match the certificate | `identity.py` |
| Downgrade to TLS 1.2 | Both sides require TLS 1.3 | `identity.py` |

The tests are in `attacks/`. Run them all with `./attacks/run_all.sh`, and the mission with `./run_demo.sh secure`.

**What happened in each test**

- **Sniffing:** PlainLink gave 207 readable frames, SecureLink gave 0.
- **Tampering:** on PlainLink, we rewrote the position and the CRC, and the GCS believed it. On SecureLink, we changed one byte, the link closed and the drone reconnected.
- **Replay:** on PlainLink, the drone flew to x = 2.95 again. On SecureLink, it didn't move in either case. The link closed and reconnected.
- **Delayed command:** the mission freezes the link for 1.6 s. Before the check, the drone ran the command 1.5 s late. With the check, it drops the command and the link stays Secure.
- **Rogue GCS:** on PlainLink, the drone connects to it. On SecureLink, the drone says REJECTED in both cases and never connects. It tries again every second and is refused each time.
- **Drone 2 claims to be drone 1:** the GCS closes the connection and never accepts the telemetry.
- **Downgrade:** the drone and the GCS both refuse a side that only offers TLS 1.2, even with the right keys.

## 4. What don't we protect against?

**The Wi-Fi is jammed**

- We don't stop this. If the signal is blocked, encryption can't help. The drone goes to Reconnecting, takes no commands, and keeps doing its last instruction.
- Someone could also overload the GCS with too many connections. We don't stop that either.

**A lost drone's keys**

- An attacker can take the drone's keys and act as the drone. We can't cancel its certificate yet, so it works until it expires, at most 90 days.
- Future design: if the drone sends back a location outside a certain radius, or has no heartbeat for more than 10 s, we treat it as possibly lost. The GCS marks it and stops the connection. A person has to retrieve it, and decide if we revoke its certificate.

**A stolen CA key**

- With the CA private key, you can sign any certificate. An attacker could then prove they are any drone or any GCS.

**What an attacker can still see without any keys**

- They can't see any readable frames, but they can see how many bytes went by, when, and between which machines.
- The size can give away the type of message. In `replay.py`, we found the encrypted command by its size, 61 bytes.
