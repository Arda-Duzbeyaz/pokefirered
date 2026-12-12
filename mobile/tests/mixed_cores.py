"""Use real, pinned VBA-M and mGBA CPUs with a tiny original ARM test program.

This exercises their working RAM and bridge transport on Linux. It does not
exercise iOS, Android or the FireRed battle/trade game logic.
"""
import ctypes as c
import os
import struct
import unittest

from test_bridge import Core, MobileBridgeTests, PRESENCE, DIRECT


class Game(c.Structure):
    _fields_ = [("path", c.c_char_p), ("data", c.c_void_p), ("size", c.c_size_t), ("meta", c.c_char_p)]


class Descriptor(c.Structure):
    _fields_ = [("flags", c.c_uint64), ("ptr", c.c_void_p)] + [
        (field, c.c_size_t) for field in ("offset", "start", "select", "disconnect", "length")
    ] + [("addrspace", c.c_char_p)]


class MemoryMap(c.Structure):
    _fields_ = [("descriptors", c.POINTER(Descriptor)), ("count", c.c_uint)]


def mailbox_program(mailboxes):
    # Branch past the GBA header, copy the mailbox data into EWRAM, then spin.
    rom = bytearray(0xEC)
    struct.pack_into("<I", rom, 0, 0xEA00002E)
    rom[0xA0:0xAC] = b"LINK SMOKE  "
    rom[0xB2] = 0x96
    rom[0xBD] = (-sum(rom[0xA0:0xBD]) - 0x19) & 0xFF
    struct.pack_into("<11I", rom, 0xC0, 0xE59F0018, 0xE28F1020, 0xE59F2018,
                     0xE4913004, 0xE4803004, 0xE2522001, 0x1AFFFFFB, 0xEAFFFFFE,
                     0x02000000 + PRESENCE, 0, len(mailboxes) // 4)
    return bytes(rom + mailboxes).ljust(4096, b"\0")


class EmulatedCore(Core):
    def __init__(self, directory, name, x):
        super().__init__(directory, name, x)
        fixture = bytes(self.ram[PRESENCE:DIRECT + 40])
        self.rom = c.create_string_buffer(mailbox_program(fixture))
        self.cpu = c.CDLL(os.environ["VBAM_SO" if name == "RED" else "MGBA_SO"])
        self.callbacks = {
            "environment": c.CFUNCTYPE(c.c_bool, c.c_uint, c.c_void_p)(self.environment),
            "video_refresh": c.CFUNCTYPE(None, c.c_void_p, c.c_uint, c.c_uint, c.c_size_t)(lambda *_: None),
            "audio_sample_batch": c.CFUNCTYPE(c.c_size_t, c.c_void_p, c.c_size_t)(lambda _, length: length),
            "audio_sample": c.CFUNCTYPE(None, c.c_int16, c.c_int16)(lambda *_: None),
            "input_poll": c.CFUNCTYPE(None)(lambda: None),
            "input_state": c.CFUNCTYPE(c.c_int16, *(c.c_uint,) * 4)(lambda *_: 0),
        }
        for role, callback in self.callbacks.items():
            getattr(self.cpu, "retro_set_" + role)(callback)
        self.cpu.retro_init()
        self.cpu.retro_load_game.restype = c.c_bool
        game = Game(b"smoke.gba", c.addressof(self.rom), len(self.rom) - 1, None)
        self.ram = None
        if not self.cpu.retro_load_game(c.byref(game)) or self.ram is None:
            raise AssertionError(f"{name} could not load the fixture and expose GBA work RAM")
        for _ in range(20):
            self.cpu.retro_run()
        if bytes(self.ram[PRESENCE:DIRECT + 40]) != fixture:
            raise AssertionError(f"{name} failed to run the ARM program")

    def environment(self, cmd, data):
        if cmd == (36 | 0x10000):  # RETRO_ENVIRONMENT_SET_MEMORY_MAPS
            memory = c.cast(data, c.POINTER(MemoryMap)).contents
            for i in range(memory.count):
                entry = memory.descriptors[i]
                if entry.start == 0x02000000 and entry.length == 0x40000 and entry.ptr:
                    self.ram = (c.c_ubyte * entry.length).from_address(entry.ptr + entry.offset)
            return True
        return cmd in (10, 11)

    def frame(self):
        self.cpu.retro_run()
        super().frame()

    def shutdown(self):
        self.cpu.retro_unload_game()
        self.cpu.retro_deinit()
        self.callbacks.clear()


class MixedCoreTests(MobileBridgeTests):
    def make_core(self, name, x):
        core = EmulatedCore(self.temp.name, name, x)
        self.addCleanup(core.shutdown)
        return core


if __name__ == "__main__":
    unittest.main(defaultTest="MixedCoreTests")
