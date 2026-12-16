"""Create an original GBA test program and check a simulator/desktop connection."""
import asyncio
import json
import os
from pathlib import Path
import plistlib
import struct
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "netplay"))
sys.path.insert(0, str(ROOT / "mobile/tests"))
from gdb_bridge import WorldConnection
from server import WorldServer

APP_ID = "org.fireredlink.smoke"
# Two active battlers with public move, level and HP data on turn eight.
BATTLE = struct.pack("<4BHHBBHHBB12x", 2, 8, 0, 0, 25, 33, 20, 75, 16, 17, 18, 60)


def make_app(app):
    # Reuse the same original ARM boot program as the headless crossplay tests.
    os.environ["FIRERED_BRIDGE_SO"] = str(app / "Frameworks/GBADeltaCore.framework/GBADeltaCore")
    from mixed_cores import mailbox_program, PRESENCE, DIRECT
    roster = DIRECT - PRESENCE + 40
    data = bytearray(roster + 420)
    struct.pack_into("<IHHII8BI", data, 0, 0x4B4E544F, 4, 64, 2, 0, 1, 0, 4, 1, 37, 11, 15, 1, 0)
    struct.pack_into("<IHH", data, 0x40, 0x4B4C4E54, 6, 1320)
    struct.pack_into("<I", data, DIRECT - PRESENCE, 0x444C4E54)
    struct.pack_into("<IHH", data, roster, 0x54534F52, 1, 420)
    data[roster + 392:] = BATTLE
    program = bytearray(mailbox_program(data))
    program[0xAC:0xB0] = b"TEST"
    program[0xBD] = (-sum(program[0xA0:0xBD]) - 0x19) & 0xFF
    program[0xF00:0xF0C] = b"FLASH1M_V103"
    (app / "mailbox.gba").write_bytes(program)
    (app / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleName": "Smoke", "CFBundleExecutable": "Smoke",
        "CFBundleIdentifier": APP_ID, "CFBundlePackageType": "APPL",
        "CFBundleVersion": "1", "CFBundleShortVersionString": "1.0",
        "CFBundleSupportedPlatforms": ["iPhoneSimulator"], "MinimumOSVersion": "17.4",
        "UIDeviceFamily": [1], "UILaunchScreen": {}, "UIApplicationSceneManifest": {},
    }))


def sim(*args, timeout=60):
    return subprocess.check_output(["xcrun", "simctl", *args], text=True, timeout=timeout).strip()


async def keep_desktop_online(desktop):
    while True:
        desktop.heartbeat_if_due()
        await asyncio.sleep(.25)


async def run(device, screen, directory):
    folder = Path(await asyncio.to_thread(sim, "get_app_container", device, APP_ID, "data"))
    documents = folder / "Documents"
    result = documents / "result"
    trace = documents / "trace"
    server = WorldServer(directory / "world.db")
    host, port = await server.start(port=0)
    desktop = WorldConnection(host, port, "kanto", "PC", 0, directory / "pc.json")
    keepalive = None
    try:
        await asyncio.to_thread(desktop.connect, (1, 0, 3, 1, 37, 12, 15, 1, 0))
        # A different turn number lets the test distinguish the two directions.
        desktop._send({"type": "battle_view", "data": (b"\x02\x09" + BATTLE[2:]).hex()})
        keepalive = asyncio.create_task(keep_desktop_online(desktop))
        os.environ["SIMCTL_CHILD_WORLD_PORT"] = str(port)
        print(await asyncio.to_thread(sim, "launch", device, APP_ID))
        online = []
        received_battle = False
        departures = 0
        for _ in range(240):
            if keepalive.done():
                keepalive.result()
            for message in desktop.poll():
                if message["type"] == "player_joined":
                    assert message["player"]["x"] == 11, message["type"]
                    assert message["player"]["tag"] == "IOS"
                    assert message["player"]["colour"] == 1
                    player_id = message["player"]["playerId"]
                    online.append(player_id)
                    print(f"{time.time():.3f} joined {player_id}", flush=True)
                if message["type"] == "player_state" and message["player"].get("battleView"):
                    assert message["player"]["battleView"] == BATTLE.hex()
                    received_battle = True
                if message["type"] == "player_left":
                    departures += 1
                    print(f"{time.time():.3f} left {message['playerId']}", flush=True)
            status = result.read_text() if result.exists() else ""
            if status == "MENU" and not screen.exists():
                await asyncio.sleep(1.5)
                await asyncio.to_thread(sim, "io", device, "screenshot", str(screen))
            if status.startswith("FAIL"):
                raise RuntimeError(status)
            if status == "PASS" and departures >= 2:
                assert received_battle, "Missing live battle from the iPhone bridge"
                assert departures == len(online) == 2 and len(set(online)) == 1 and screen.exists(), (
                    f"Unexpected presence events. Joins {len(online)}, departures {departures}"
                )
                print("Simulator passed. Rendered GBA frames, round-tripped a 128 KiB save, "
                      "checked trainer tags, colours and battle sharing, paused, reconnected "
                      "with the same ID and went offline.")
                return
            await asyncio.sleep(.25)
        raise TimeoutError(f"Simulator status {status!r}. Joins {len(online)}, departures {departures}")
    finally:
        if trace.exists():
            print(trace.read_text(), flush=True)
        if keepalive is not None:
            keepalive.cancel()
            await asyncio.gather(keepalive, return_exceptions=True)
        desktop.close()
        await server.close()


if __name__ == "__main__":
    if sys.argv[1] == "bundle":
        make_app(Path(sys.argv[2]))
    elif sys.argv[1] == "device":
        # First CoreSimulator startup mounts the runtime images on a fresh Mac.
        devices = json.loads(sim("list", "devices", "available", "-j", timeout=240))["devices"]
        matches = [(int(k.split("iOS-")[1].split("-")[0]), d["udid"])
                   for k, values in devices.items() if "iOS-" in k
                   for d in values if d["name"].startswith("iPhone") and d["state"] == "Shutdown"]
        print(max(matches)[1])
    else:
        with tempfile.TemporaryDirectory() as directory:
            asyncio.run(run(sys.argv[1], Path(sys.argv[2]), Path(directory)))
