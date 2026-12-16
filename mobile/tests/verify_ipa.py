"""Check a Delta device archive without signing it or unzipping files to disk."""
import hashlib
from pathlib import Path
import plistlib
import struct
import sys
import zipfile

APP = "Payload/Delta.app/"
CORE = "Frameworks/GBADeltaCore.framework/GBADeltaCore"


def check(condition, description):
    if not condition:
        raise ValueError(description)


def device_binary(binary):
    # Thin little-endian Mach-O 64, CPU_TYPE_ARM64. Also check LC_BUILD_VERSION
    # for PLATFORM_IOS, since simulator ARM64 binaries use the same CPU type.
    magic, cpu, _, _, count, total = struct.unpack_from("<6I", binary)
    check((magic, cpu) == (0xFEEDFACF, 0x0100000C), "Expected an arm64 Mach-O")
    offset = 32
    for _ in range(count):
        command, size = struct.unpack_from("<II", binary, offset)
        check(size >= 8 and offset + size <= 32 + total <= len(binary), "Invalid load command")
        if command == 0x32:
            check(struct.unpack_from("<I", binary, offset + 8)[0] == 2, "Expected an iOS device build")
            return
        offset += size
    raise ValueError("Missing iOS device platform")


def verify(path):
    with zipfile.ZipFile(path) as archive:
        check(archive.testzip() is None, "Archive checksum failed")
        for name in archive.namelist():
            check(not name.lower().endswith((".gba", ".sav", ".srm", ".mobileprovision",
                                             ".p12", ".p8", "fireredlinkidentity.json")),
                  f"Unexpected private or game file {name}")
        info = plistlib.loads(archive.read(APP + "Info.plist"))
        check(info["CFBundleIdentifier"] == "org.fireredlink.delta", "Incorrect app ID")
        check(info["CFBundleDisplayName"] == "FireRed Link", "Incorrect display name")
        check("iPhoneOS" in info["CFBundleSupportedPlatforms"], "Missing iPhoneOS support")
        check(info.get("NSLocalNetworkUsageDescription"), "Missing network permission reason")
        main = archive.read(APP + info["CFBundleExecutable"])
        core = archive.read(APP + CORE)
        device_binary(main)
        device_binary(core)
        for selector in (b"configureFireRedHost:port:trainer:avatar:", b"fireRedPeerCount",
                         b"serviceFireRedMenu", b"disconnectFireRed", b"suspendFireRed"):
            check(selector in core and selector in main, f"Missing bridge selector {selector}")
        # An older GBA core exports the same Objective-C selectors but has only
        # three remote slots. Require the new battle protocol in the device build.
        for field in (b"battleViewBytes", b"battle_view"):
            check(field in core, f"Missing 20-player bridge field {field!r}")
        for notice in ("Delta-AGPL.txt", "VBA-M.txt", "LICENSE-FireRedLink", "LICENSE-nlohmann",
                       "LICENSE-PicoSHA2", "SOURCE.txt"):
            check(archive.read(APP + "FireRedLinkLicenses/" + notice), f"Missing {notice}")
        print(info["CFBundleDisplayName"], info["CFBundleIdentifier"], "iOS", info["MinimumOSVersion"])
        print("Verified iPhone arm64 app and GBA framework, 20-player bridge, notices and archive contents.")
        print("SHA256", hashlib.sha256(Path(path).read_bytes()).hexdigest())


if __name__ == "__main__":
    verify(sys.argv[1])
