"""Attack 5: a real drone with the wrong ID, and a downgrade to TLS 1.2.

Wrong ID: drone 2, with its own valid keys, claims to be drone 1.
Downgrade: one side only offers TLS 1.2, even though it has the right keys.
Each attack has a check next to it that must succeed, to show that the test itself works.
"""
import asyncio
import ssl
import sys

from mitm import GCS_PORT, ROOT, start_drone, start_gcs, stop


async def wrong_id(drone_id, should_accept):
    """Runs the real drone with drone 2's keys, but lets it claim any ID."""
    gcs = await start_gcs("secure")
    await asyncio.sleep(1)
    drone = await asyncio.create_subprocess_exec(
        str(ROOT / "drone_sim/build/drone_sim"), "--id", str(drone_id), "--gcs", f"127.0.0.1:{GCS_PORT}",
        "--link", "secure", "--keys", "keys/drone2", cwd=ROOT,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    await asyncio.sleep(3)
    await stop(drone)
    accepted = f"drone {drone_id} link up" in await stop(gcs)
    print(f"drone 2's keys, claims ID {drone_id}         accepted: {accepted}")
    return accepted == should_accept


def tls(role, keys, version):
    """TLS settings with real keys, but only one TLS version allowed."""
    ctx = ssl.SSLContext(role)
    ctx.load_cert_chain(ROOT / keys / "cert.pem", ROOT / keys / "key.pem")
    ctx.load_verify_locations(ROOT / keys / "ca.crt")
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.minimum_version = ctx.maximum_version = version
    return ctx


async def old_drone(version, should_accept):
    """A fake drone with drone 1's real keys connects to the real GCS."""
    gcs = await start_gcs("secure")
    await asyncio.sleep(1)
    try:
        _, writer = await asyncio.open_connection(
            "127.0.0.1", GCS_PORT, ssl=tls(ssl.PROTOCOL_TLS_CLIENT, "keys/drone1", version))
        writer.close()
        accepted = True
    except (ssl.SSLError, ConnectionError):
        accepted = False
    await stop(gcs)
    print(f"GCS,   other side only offers {version.name}  accepted: {accepted}")
    return accepted == should_accept


async def old_gcs(version, should_accept):
    """A fake GCS with the GCS's real keys waits for the real drone."""
    handshakes = []

    async def on_drone(_reader, writer):
        handshakes.append(1)             # only called after a complete handshake
        writer.close()

    server = await asyncio.start_server(
        on_drone, "127.0.0.1", GCS_PORT, ssl=tls(ssl.PROTOCOL_TLS_SERVER, "keys/gcs", version))
    drone = await start_drone("secure", port=GCS_PORT)
    await asyncio.sleep(3)
    await stop(drone)
    server.close()
    print(f"drone, other side only offers {version.name}  accepted: {bool(handshakes)}")
    return bool(handshakes) == should_accept


async def main():
    ok = await wrong_id(2, should_accept=True)
    ok &= await wrong_id(1, should_accept=False)
    for test in (old_drone, old_gcs):
        ok &= await test(ssl.TLSVersion.TLSv1_3, should_accept=True)
        ok &= await test(ssl.TLSVersion.TLSv1_2, should_accept=False)
    print("PASS: a wrong drone ID and TLS 1.2 are both refused" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
