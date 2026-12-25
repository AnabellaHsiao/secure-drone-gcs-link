# AI usage

I used Claude for this project. I had worked with certificates and TLS 1.3 before, but I am new to C++ and drones, so I used it both to write code and to learn.

## What I used AI for

- **Code:** I gave AI the starter `PlainLink` and told it what I needed: the same TCP connection, secured with TLS 1.3, and certificates signed by our own CA. It wrote the first drafts of most of the code, including `SecureLink`, `provision.sh`, the attack scripts and `measure.py`. I reviewed them, asked for changes and tested them.
- **Documents:** I wrote notes and parts of the text, and AI helped with structure, grammar and first drafts.
- **Learning:** I knew the basics of TLS, so I used AI to understand how security works on a drone: what happens when the link drops, when a command arrives late, or when a drone is lost.

## What I decided

Some of these started as my ideas, and some came from discussing the options with AI. I made the final choice.

- **The protocol:** TLS 1.3 with a CA and certificates, on top of the starter link.
- **What to protect against,** and which attacks to test.
- **Late commands:** the drone drops any command older than 500 ms, measured with its own clock.
- **Connecting:** one 2 s limit shared by all the steps.
- **Lost drone:** the future design, where the GCS marks a drone as possibly lost and a person decides whether to revoke it.

## What I checked myself

- I ran the mission, every attack and the measurements on my Mac, and again from a fresh clone on Ubuntu.
- **I asked whether a second GCS really works with the drones.** Testing it showed two problems in the certificates: SHA-1 signatures, and a curve that was written out instead of named. Both are fixed in `provision.sh`.
- **I noticed that no test covered closing a dead connection.** The mission passed both with and without that change, so passing it proved nothing about it.
- I questioned the parts of the design I couldn't explain, and changed or rewrote them.

**I checked each attack for different cases.** One attack can happen in more than one way, so I went back over them and made sure AI put both cases in the tests:

| Attack | Case 1 | Case 2 |
| --- | --- | --- |
| Tampering | A message to the GCS | A message to the drone |
| Replay | In the same connection | After a reconnect |
| Rogue GCS | Has its own fake CA | Has a stolen drone's keys |
| Identity | Drone 2 claims to be drone 1 | One side only offers TLS 1.2 |

All of them run in `attacks/run_all.sh`.

## What AI got wrong

**In the code**

- **Late commands were missed.** The first `SecureLink` was encrypted, but still ran an old command after a freeze. TLS doesn't stop that, so I needed the 500 ms check.
- **Wrong state.** The drone showed `Rejected` when the GCS only dropped the connection. It now shows it only when a certificate is refused.
- **Connecting could freeze the drone for up to 6 s.** Each step had its own 2 s limit. Now they share one.
- **A dead connection could block a new one for up to 10 s,** because the GCS closed it politely. It now uses `abort()`.
- **The keys depended on the machine.** The first `provision.sh` used OpenSSL's defaults, which caused the certificate problems above.
- **The first tamper test didn't run,** and had to be corrected.

**In its explanations**

- **It guessed the wrong cause.** When a certificate was refused, it thought the CA had been replaced. Comparing the files showed it hadn't.
- **It left things out of the design document.** I noticed that the part about short freezes didn't say the GCS gives up on a command after 1 s.
- **It got a function name wrong** in the design document: `handle_()` instead of `_handle()`.

**What I learned:** AI can sound sure and still be wrong, so I test its code and ask why until I can explain it.

