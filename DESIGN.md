# Design

SecureLink sends the same WebSocket frames as PlainLink, but over TLS 1.3, with a certificate on both sides. It also refuses commands that arrive too late.

## Protocol choice

I chose TLS 1.3 with a certificate on both sides (mutual TLS), because both sides need to prove their identity. Each one checks that the other's certificate was signed by the same CA. Without that, a rogue GCS or a fake drone could join. It is a standard protocol with well-tested libraries: OpenSSL on the drone, and Python's `ssl` and `websockets` on the GCS. I wrote no cryptography of my own.

| Need | How TLS 1.3 covers it |
| --- | --- |
| Private | Every message is encrypted with session keys made for that connection |
| Tamper-proof | Every record has a check that needs the session key |
| Replay-proof | Every record has its own number, and every connection has new keys |
| Both sides proven | Each side shows a certificate signed by our CA, and signs the handshake with its private key |

I decided against one shared key for all the drones and the GCS. Though it's simpler, it increases rogue attack possibilities: whoever finds one lost drone could then act as any drone, or as the GCS. In our design, each device has its own key, so a lost drone 2 can only act as drone 2.

Both sides require TLS 1.3 as the minimum, so nobody can push the link down to an older version. This is set in `_tls_context()` in `secure.py` and `load_keys()` in `secure_link.cpp`.

### Change to the message format

SecureLink puts a 4-byte time stamp in front of every frame. The frame itself is unchanged, and all four message types still work.

The WebSocket header and mask bytes are then attached to the front, in `SecureLink::send_ws()`. After that, TLS encrypts all of it.

WebSocket requires the mask from the client, which is the drone.

Here's the message format from the drone to the GCS, before encryption:

```
[WebSocket header][mask: 4 random bytes][stamp: 4 time bytes][frame]
└─────── added by send_ws() ──────────┘ └─ added by send() ─┘
```

And from the GCS to the drone. There is no mask in this direction, and the stamp is the drone's own time, sent back:

```
[WebSocket header][stamp: drone's own time][frame]
└── websockets ──┘└── send(), secure.py ──┘
```

## Connecting

The drone loads its keys once, at startup. If they don't load, it never connects, and it never falls back to an insecure link. Every connection then goes through these steps:

1. **TCP:** reach the GCS.

   ```
   drone ──dials──→ GCS      only the drone does this
   drone ←───────→ GCS      once it's open, both sides can send
   ```

2. **TLS handshake:** agree on new session keys and check both certificates.

   ```
   drone ←── session keys ───→ GCS      new for every connection
   drone ←── certificate ───── GCS      drone checks: our CA? a GCS? right address?
   drone ─── certificate ────→ GCS      GCS checks: our CA? a drone?
   ```

3. **WebSocket upgrade:** the state becomes Secure only after this step.

   ```
   drone ─── "switch to WebSocket?" ──→ GCS
   drone ←── "101, yes" ────────────── GCS      now the drone is Secure
   ```

### Time limit

The three steps share one **2 s** limit. After that, the drone gives up and tries again.

In my old design, each step had its own 2 s, so connecting could take up to 6 s. The drone runs everything in one loop, so a slow or fake GCS could freeze it that long, with no telemetry. The GCS wouldn't freeze, since it just goes on to handle another drone.

## Drone ID

In the given frame format, every frame carries a drone ID, in both directions: the drone it is from, or the drone it is for. Anyone could write any number there, so the ID alone proves nothing.

There are three ways to fake an ID, and each one is stopped:

1. **Copying drone 1's certificate.** The drone has to sign the handshake with its private key. An attacker who only has the certificate can't do that.
2. **Changing the ID in a message on its way.** The session keys protect every message. A changed ID fails the TLS tamper check, and the link closes.
3. **Drone 2 writes ID 1 in its own frames.** TLS can't catch this, because drone 2's certificate is real. So the GCS compares the ID in every frame with the name in the certificate, in `_handle()` in `secure.py`. If they don't match, it closes the connection.

The private key proves who the drone is once, in the handshake. The session keys carry that through the rest of the connection.

## Link states

| State | Meaning | What happens next |
| --- | --- | --- |
| Secure | Both sides are verified, and commands are accepted | Stays until the link is lost |
| Reconnecting | No link, for example after 3 s without a heartbeat | Tries again every second |
| Rejected | One side refused the other's certificate | Tries again every second, but a person should check it |

### The two sides can show different states

Each one only reports what it saw itself:

| What happened | Drone shows | GCS shows |
| --- | --- | --- |
| Everything works | Secure | SECURE |
| The Wi-Fi is gone | Reconnecting | RECONNECTING |
| The drone finds a rogue GCS | Rejected | RECONNECTING (the real GCS just sees no drone) |
| The drone's certificate is refused | Rejected | RECONNECTING |
| Drone 2 claims to be drone 1 | Reconnecting | REJECTED, for drone 2 |

In two of these cases, the drone shows Rejected but the GCS only shows RECONNECTING:

1. **The drone meets a rogue GCS.** The real GCS isn't part of that conversation, so it only sees the drone go quiet.

   ```
   drone ──dials──→ rogue GCS      drone: "bad certificate" → Rejected

   real GCS                        sees only: "drone 1 went quiet" → RECONNECTING
   ```

2. **The drone's own certificate is bad.** The GCS refuses it, but can't tell which drone it was. The certificate might say "drone 1", but anyone can write that.

   ```
   drone ──bad certificate──→ real GCS      drone: "I was refused" → Rejected
                                            GCS: "refused someone, can't tell who" → RECONNECTING
   ```

In both cases, the drone accepts no commands, because it only takes them in the Secure state. The limit is that the operator has to read the drone's log to see why it is gone. For case 1, a next step would be for the drone to report it once it is back with the real GCS.

## Late commands

The drone drops any command older than **500 ms**.

If the Wi-Fi freezes for less than 3 s, the connection survives, and TCP delivers the old command when the link recovers. TLS can't stop this, because the command is real. It is only late.

### The time stamp

The drone doesn't see when a command was sent, so the message has to carry a time. It is always the drone's time. The GCS never puts its own time in it. It only sends the drone's newest time back.

```
drone's clock 5000 ─── [5000][telemetry] ──→ GCS keeps 5000
drone's clock 5030 ←── [5000][ARM] ──────── GCS
                       5030 - 5000 =   30 ms → accept

or, after a freeze:
drone's clock 6500 ←── [5000][ARM] ──────── GCS
                       6500 - 5000 = 1500 ms → drop
```

- **When it is checked:** on every command, in `receive()` in `secure_link.cpp`, after TLS has decrypted the message and before the drone sees the command.
- **How exact it is:** a command looks slightly older than it is, by up to about 20 ms plus travel time. That is the safe direction: an old command can never look new.
- **No ACK for a late command:** the GCS then marks it as abandoned, so both sides agree it did not run. Nothing is sent again automatically.

### Why 500 ms

The GCS waits 1 s for an ACK, which is a round trip. I gave half to the command and left half for the ACK.

```
0 ms ──── command arrives ────→ 500 ms ──── ACK returns ────→ 1000 ms
          (or it is dropped)                                  GCS gives up
```

### Two clocks

The drone and the GCS each have their own clock, and the two may not match. So each side only measures with its own:

| Check | Who checks | Clock used |
| --- | --- | --- |
| Is this command older than 500 ms? | Drone | Drone's |
| No heartbeat from the GCS for 3 s? | Drone | Drone's |
| No ACK for 1 s? | GCS | GCS's |
| No heartbeat from the drone for 3 s? | GCS | GCS's |

The ACK and heartbeat checks don't need a time stamp, because the side that waits already knows when it started waiting.

## Link drops

What happens depends on how long the link is silent. The limit is **3 s** without a heartbeat.

```
0 s ──────── 1 s ───────────────── 3 s ────────────────→
silent       GCS abandons            both sides close,
             the command             drone reconnects
└────── same connection ───────────┘└── new connection ──→
```

- **Short freeze, under 3 s:** after 1 s without an ACK, the GCS abandons the command, but not the connection. When the link comes back, TCP still delivers that command, and the drone drops it because it is older than 500 ms.
- **Long drop, 3 s or more:** both sides close the connection. The drone tries again every second with a new socket, and both certificates are checked again. Old commands can't come back, because the old connection is gone.
- **Something breaks, such as a failed tamper check:** the side that sees it closes at once, without waiting for 3 s. The drone then reconnects in the same way.

For example, a 2 s freeze:

```
0 s    GCS sends ARM, then the link freezes
1 s    GCS: "no ACK, abandoned"         but ARM is still waiting in TCP
2 s    the link comes back, TCP delivers ARM
       drone: "about 2 s old" → drop    without this check, the drone would arm
```

The GCS closes a silent link with `abort()`. A polite close waits for the other side to answer, which can take up to 10 s on a dead connection, and the GCS would ignore the drone's new connection during that time. `abort()` closes at once and throws away anything not sent yet.

## Key setup

`provision.sh` creates every key. None are in git.

- **One CA for all the devices,** valid for 365 days. Each side trusts the CA, not a list of devices.
- **One key and certificate per device,** valid for 90 days. Losing one drone doesn't expose the keys of the others.
- **Separate roles.** A drone's certificate is only valid for a drone, so it can't be used to act as a GCS.
- **Adding a GCS:** `./provision.sh add-gcs gcs2 <ip>` signs a new certificate with the same CA. The drones need no change, because they trust the CA. I ran both GCSs at the same time on Ubuntu, each with its own drone, and both links were Secure.
- **No password on the private keys,** so the drone can reconnect without a person typing one. The cost is that anyone who copies a key can act as that device.

### Same result on every machine

The script names the P-256 curve and the SHA-256 hash itself, because the defaults depend on the OpenSSL version. The one on my Mac signed with SHA-1, which Python refused as too weak. It also wrote out the whole curve instead of naming it, and the drone refused that. Setting both in the script fixed the two issues.

### In real use

Each drone would make its own private key and only send a request to be signed, so the key never leaves the drone. The CA key would be kept offline, with a backup. Losing or replacing it means new keys for every drone.

## Lost-drone plan

There is no way to revoke one drone yet. A lost drone's certificate works until it expires, at most 90 days after it was made.

- **What the finder can do:** connect as that drone and send false telemetry. They can't pose as a GCS or as another drone, and can't read the other drones' traffic.
- **What to do today:** delete `keys/`, run `provision.sh` again and load new keys on every remaining drone. It works, but one lost drone means updating all of them.
- **If the GCS laptop is lost:** treat the CA as stolen too, because in this setup its key is on the same laptop. Make a new CA and new keys for everything.

### Future design

1. If the drone sends back a location outside a certain radius, or has no heartbeat for more than 10 s, the GCS marks it as possibly lost and stops the connection.
2. A person has to retrieve it, and decide if we revoke its certificate.
3. The GCS keeps a list of revoked drones and checks it right after the handshake. It refuses drone 2, while drones 1 and 3 keep flying with the keys they have.

## Cost

On Ubuntu, SecureLink was not slower than PlainLink, and it used about 1.4% more of one CPU core. `measure.py` sent 2000 commands per link at 50 Hz and timed each one until its ACK came back. The full results are in `metrics.csv`.

| Link | Typical (p50) | Slow case (p99) | Drone CPU |
| --- | --- | --- | --- |
| PlainLink | 32.60 ms | 96.36 ms | 0.66% |
| SecureLink | 28.37 ms | 94.71 ms | 2.03% |

- **Why SecureLink isn't slower:** it sets `TCP_NODELAY`, so TCP sends small messages at once and doesn't hold them back. PlainLink doesn't, so this is not a measurement of encryption alone.
- **Where the delay comes from:** mostly the drone's loop, which looks for messages every 20 ms, and the virtual machine I measured in. On my Mac, without a virtual machine, the same test gave 12.34 / 30.42 ms for PlainLink and 13.79 / 34.78 ms for SecureLink.
- **Is it fast enough?** Yes. The slow case is under 100 ms, and the drone accepts commands up to 500 ms old.

## Testing

`attacks/run_all.sh` runs every attack against the real drone and GCS. Each attack must also work on PlainLink, or have a check that must succeed, so a test can't pass by accident. `THREAT_MODEL.md` lists the results.

## Known limits

- **No revocation yet.** See the lost-drone plan above.
- **Keys are plain files on the drone.** Whoever has the drone can copy them. A production drone should keep its private key in a secure chip.
- **The drone's clock must be right.** Certificates expire, and drones fly without internet, so the clock has to be set before a flight.
- **A lost ACK.** If the link freezes right after the drone accepts a command, the GCS calls it abandoned although it ran. The telemetry field `last_cmd_id` shows the truth.
- **Jamming.** Someone who blocks the Wi-Fi can cut the link. Encryption can't stop that.
- **Repeated code.** SecureLink repeats some WebSocket code from PlainLink. I left the starter code untouched and spent the time on the security tests. The next step would be one WebSocket class with two transports.
