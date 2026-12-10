#!/usr/bin/env python3
"""Bridge FireRed's EWRAM mailbox to the four-player world server via mGBA GDB.

This is a development adapter. It expects mGBA's local GDB server to be enabled
on 127.0.0.1:2345 and a ROM map file containing the gNetplayMailbox symbol.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import select
import socket
import struct
import sys
import time
from pathlib import Path
from typing import Any

MAILBOX_MAGIC = 0x4B4E544F
MAILBOX_VERSION = 3
MAILBOX_HEADER = struct.Struct("<IHHII")
PLAYER_STATE = struct.Struct("<8BI")
REMOTE_PLAYER_COUNT = 3
LOCAL_STATE_READY = 1 << 0
MAILBOX_SIZE = MAILBOX_HEADER.size + PLAYER_STATE.size * (1 + REMOTE_PLAYER_COUNT)
LOCAL_STATE_OFFSET = MAILBOX_HEADER.size
REMOTE_SEQUENCE_OFFSET = 12
REMOTE_STATES_OFFSET = MAILBOX_HEADER.size + PLAYER_STATE.size

LINK_MAILBOX_MAGIC = 0x4B4C4E54
LINK_MAILBOX_VERSION = 4
LINK_QUEUE_CAPACITY = 16
MAX_PENDING_LINK_FRAMES = 64
LINK_GAME_JOIN_REQUESTED = 1 << 0
LINK_BRIDGE_CONNECTED = 1 << 0
LINK_BRIDGE_WAITING = 1 << 1
LINK_BRIDGE_SESSION_READY = 1 << 2
LINK_BRIDGE_SESSION_FAILED = 1 << 3
LINK_BRIDGE_HEARTBEAT = 1 << 4
LINK_MAILBOX_HEADER = struct.Struct("<IHHIIHBBIIIII")
LINK_TX_PACKET = struct.Struct("<8H")
LINK_RX_PACKET = struct.Struct("<32H")
LINK_TX_OFFSET = LINK_MAILBOX_HEADER.size
LINK_RX_OFFSET = LINK_TX_OFFSET + LINK_QUEUE_CAPACITY * LINK_TX_PACKET.size
LINK_MAILBOX_SIZE = LINK_RX_OFFSET + LINK_QUEUE_CAPACITY * LINK_RX_PACKET.size

LINK_COMMAND_LABELS = {
    0x2222: "LINK_TYPE",
    0xBBBB: "BLOCK_INIT",
    0x8888: "BLOCK_CONT",
    0xCCCC: "BLOCK_REQUEST",
    0xCAFE: "HELD_KEYS",
    0x5FFF: "READY_CLOSE",
    0x2FFE: "READY_STANDBY",
}


def increment_link_command_count(counts: dict[int, int], command: int) -> None:
    command &= 0xFFFF
    if command:
        counts[command] = counts.get(command, 0) + 1


def format_link_command_counts(counts: dict[int, int]) -> str:
    parts = []
    for command, count in sorted(counts.items()):
        label = LINK_COMMAND_LABELS.get(command, f"0x{command:04X}")
        parts.append(f"{label}={count}")
    return ", ".join(parts) or "none"


class BridgeError(RuntimeError):
    pass


class MailboxNotReady(BridgeError):
    """The ROM has not published its mailbox yet; keep the GDB session alive."""


def checksum(payload: bytes) -> int:
    return sum(payload) & 0xFF


def encode_packet(payload: bytes) -> bytes:
    return b"$" + payload + b"#" + f"{checksum(payload):02x}".encode("ascii")


def parse_map_symbol(map_path: str | Path, symbol: str = "gNetplayMailbox") -> int:
    """Read a GNU ld map symbol address from a FireRed link map."""
    import re

    text = Path(map_path).read_text(encoding="utf-8", errors="replace")
    patterns = (
        re.compile(rf"^\s*0x([0-9a-fA-F]{{8}})\s+{re.escape(symbol)}(?:\s|$)", re.MULTILINE),
        re.compile(rf"^\s*0x([0-9a-fA-F]{{8}})\s+{re.escape(symbol)}\s*=", re.MULTILINE),
    )
    for pattern in patterns:
        match = pattern.search(text)
        if match:
            address = int(match.group(1), 16)
            if not 0x02000000 <= address < 0x02040000:
                raise BridgeError(f"{symbol} is not in GBA EWRAM: 0x{address:08X}")
            return address
    raise BridgeError(f"Could not find {symbol} in {map_path}; build the ROM with its map file enabled")


class GDBRemote:
    """Small synchronous GDB Remote Serial Protocol client for mGBA's stub."""

    def __init__(self, host: str = "127.0.0.1", port: int = 2345, timeout: float = 5.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass

    def resume(self) -> None:
        """Resume emulation after mGBA attaches its GDB debugger.

        mGBA pauses the core when a GDB client connects. The remote protocol's
        continue command has an ACK but no response packet, so consume only the
        ACK here. Subsequent memory commands are serviced while the game runs.
        """
        packet = encode_packet(b"c")
        try:
            self.sock.sendall(packet)
            acknowledgement = self._recv_exact(1)
            if acknowledgement == b"-":
                self.sock.sendall(packet)
                acknowledgement = self._recv_exact(1)
            if acknowledgement != b"+":
                raise BridgeError(
                    f"unexpected acknowledgement to GDB continue command: {acknowledgement!r}"
                )
        except socket.timeout as error:
            raise BridgeError("mGBA did not acknowledge the GDB continue command") from error

    def _recv_exact(self, count: int) -> bytes:
        chunks = bytearray()
        while len(chunks) < count:
            part = self.sock.recv(count - len(chunks))
            if not part:
                raise BridgeError("mGBA GDB connection closed")
            chunks.extend(part)
        return bytes(chunks)

    def _recv_packet(self, marker_consumed: bool = False, acknowledge: bool = True) -> bytes:
        if not marker_consumed:
            while True:
                marker = self._recv_exact(1)
                if marker == b"$":
                    break
                # Ignore asynchronous console/stop bytes; memory commands should
                # normally receive a plain ACK followed by one response packet.
        payload = bytearray()
        while True:
            char = self._recv_exact(1)
            if char == b"#":
                break
            payload.extend(char)
        expected = int(self._recv_exact(2), 16)
        actual = checksum(bytes(payload))
        if expected != actual:
            self.sock.sendall(b"-")
            raise BridgeError(f"bad GDB response checksum: expected {expected:02x}, got {actual:02x}")
        if acknowledge:
            self.sock.sendall(b"+")
        return bytes(payload)

    def command(self, command: str) -> str:
        packet = encode_packet(command.encode("ascii"))
        try:
            self.sock.sendall(packet)
            first = self._recv_exact(1)
            if first == b"-":
                self.sock.sendall(packet)
                first = self._recv_exact(1)
            if first not in (b"+", b"$"):
                raise BridgeError(f"unexpected GDB acknowledgement: {first!r}")
            if first == b"$":
                # In no-ack mode the response packet follows immediately; do not
                # send an ACK byte that could be mistaken for the next command.
                return self._recv_packet(marker_consumed=True, acknowledge=False).decode("ascii")
            return self._recv_packet().decode("ascii")
        except socket.timeout as error:
            raise BridgeError(f"mGBA GDB command {command!r} timed out") from error

    def read_memory(self, address: int, size: int) -> bytes:
        response = self.command(f"m{address:x},{size:x}")
        if response.startswith("E"):
            raise BridgeError(f"mGBA rejected memory read at 0x{address:08X}: {response}")
        try:
            data = bytes.fromhex(response)
        except ValueError as error:
            raise BridgeError(f"invalid GDB memory response: {response[:80]}") from error
        if len(data) != size:
            raise BridgeError(f"short GDB memory read: wanted {size}, received {len(data)}")
        return data

    def write_memory(self, address: int, data: bytes) -> None:
        response = self.command(f"M{address:x},{len(data):x}:{data.hex()}")
        if response != "OK":
            raise BridgeError(f"mGBA rejected memory write at 0x{address:08X}: {response}")


class WorldConnection:
    def __init__(self, host: str, port: int, world: str, trainer_name: str,
                 gender: int, identity_file: Path):
        self.host = host
        self.port = port
        self.world = world
        self.trainer_name = trainer_name
        self.gender = gender
        self.identity_file = identity_file
        self.sock: socket.socket | None = None
        self.rx = bytearray()
        self.player_id: str | None = None
        self.resume_token: str | None = None
        self.players: dict[str, dict[str, Any]] = {}
        self.move_sequence = 0
        self.last_heartbeat = 0.0
        self.link_join_requested = False
        self.link_waiting = False
        self.link_session_id: str | None = None
        self.link_type: int | None = None
        self.link_slot: int | None = None
        self.link_player_count = 0
        self.link_frames: list[dict[str, Any]] = []
        self.link_failed = False
        self.link_generation: int | None = None
        self.link_tx_frames = 0
        self.link_rx_frames = 0
        self.link_rx_total_frames = 0
        self.link_rx_idle_frames = 0
        self.link_tx_commands: dict[int, int] = {}
        self.link_rx_commands: list[dict[int, int]] = [{} for _ in range(4)]
        self.link_tx_pending = 0
        self.link_rx_pending = 0
        self.link_last_diag = 0.0

    def connect(self) -> None:
        identity: dict[str, Any] = {}
        if self.identity_file.exists():
            try:
                identity = json.loads(self.identity_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                identity = {}

        # A server database may have been reset while a desktop identity file
        # survived. In that case the old resume token is no longer recognised.
        # Discard only that stale identity and retry once as a new trainer.
        for attempt in range(2):
            self.sock = socket.create_connection((self.host, self.port), timeout=5)
            self.sock.settimeout(5)
            hello: dict[str, Any] = {
                "type": "hello", "protocol": 1, "world": self.world,
                "trainer": {"name": self.trainer_name, "gender": self.gender},
            }
            has_resume_identity = (
                identity.get("world") == self.world
                and identity.get("playerId")
                and identity.get("resumeToken")
            )
            if has_resume_identity:
                hello["playerId"] = identity["playerId"]
                hello["resumeToken"] = identity["resumeToken"]
            self._send(hello)
            welcome = self._read_message()
            if welcome.get("type") == "error":
                code = welcome.get("code")
                self.sock.close()
                self.sock = None
                if code == "resume_denied" and has_resume_identity and attempt == 0:
                    identity = {}
                    try:
                        self.identity_file.unlink()
                    except FileNotFoundError:
                        pass
                    continue
                raise BridgeError(
                    f"world server rejected connection: {code} - {welcome.get('message')}"
                )
            if welcome.get("type") != "welcome":
                self.sock.close()
                self.sock = None
                raise BridgeError(f"expected welcome from world server, received {welcome.get('type')}")
            break
        else:
            raise BridgeError("could not establish a world session")

        self.player_id = welcome["playerId"]
        self.resume_token = welcome["resumeToken"]
        self.players = {p["playerId"]: p for p in welcome.get("players", []) if p.get("online", True)}
        self.identity_file.parent.mkdir(parents=True, exist_ok=True)
        temporary_identity = self.identity_file.with_suffix(self.identity_file.suffix + ".tmp")
        temporary_identity.write_text(json.dumps({
            "world": self.world,
            "playerId": self.player_id,
            "resumeToken": self.resume_token,
        }, indent=2), encoding="utf-8")
        temporary_identity.replace(self.identity_file)
        try:
            self.identity_file.chmod(0o600)
        except OSError:
            pass
        self.sock.setblocking(False)
        self.last_heartbeat = time.monotonic()

    def _send(self, message: dict[str, Any]) -> None:
        if self.sock is None:
            raise BridgeError("world server is not connected")
        payload = json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\n"
        self.sock.sendall(payload)

    def _read_message(self) -> dict[str, Any]:
        assert self.sock is not None
        # Preserve any complete messages received in the same TCP read as the
        # welcome packet; poll() will consume them immediately after connect.
        while b"\n" not in self.rx:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise BridgeError("world server closed the connection")
            self.rx.extend(chunk)
        line, _, remainder = self.rx.partition(b"\n")
        self.rx = bytearray(remainder)
        return json.loads(line.decode("utf-8"))

    def poll(self) -> list[dict[str, Any]]:
        if self.sock is None:
            raise BridgeError("world server is not connected")
        messages: list[dict[str, Any]] = []
        while True:
            try:
                chunk = self.sock.recv(4096)
            except BlockingIOError:
                break
            if not chunk:
                raise BridgeError("world server disconnected")
            self.rx.extend(chunk)
        while b"\n" in self.rx:
            line, _, remainder = self.rx.partition(b"\n")
            self.rx = bytearray(remainder)
            if line:
                message = json.loads(line.decode("utf-8"))
                messages.append(message)
                self._apply_message(message)
        return messages

    def _apply_message(self, message: dict[str, Any]) -> None:
        kind = message.get("type")
        if kind in ("player_joined", "player_state"):
            player = message.get("player")
            if isinstance(player, dict) and player.get("playerId") != self.player_id:
                self.players[player["playerId"]] = player
        elif kind == "player_left":
            self.players.pop(message.get("playerId"), None)
        elif kind == "snapshot":
            self.players = {
                p["playerId"]: p for p in message.get("players", [])
                if p.get("playerId") != self.player_id and p.get("online", True)
            }
        elif kind == "link_waiting":
            self.link_join_requested = True
            self.link_waiting = True
            self.link_type = int(message.get("linkType", 0))
        elif kind == "link_ready":
            self.link_join_requested = True
            self.link_waiting = False
            self.link_session_id = str(message["sessionId"])
            self.link_type = int(message["linkType"])
            self.link_slot = int(message["playerSlot"])
            self.link_player_count = int(message["playerCount"])
            self.link_frames.clear()
            self.link_failed = False
            self.link_tx_frames = 0
            self.link_rx_frames = 0
            self.link_rx_total_frames = 0
            self.link_rx_idle_frames = 0
            self.link_tx_commands = {}
            self.link_rx_commands = [{} for _ in range(4)]
            self.link_tx_pending = 0
            self.link_rx_pending = 0
            self.link_last_diag = time.monotonic()
            print(
                f"Cable Club session ready: slot {self.link_slot + 1}/"
                f"{self.link_player_count}, link type 0x{self.link_type:04X}."
            )
        elif kind == "link_frame":
            if message.get("sessionId") == self.link_session_id:
                if len(self.link_frames) >= MAX_PENDING_LINK_FRAMES:
                    raise BridgeError("incoming Cable Club frame queue overflow")
                self.link_frames.append(message)
        elif kind == "link_end":
            if message.get("sessionId") == self.link_session_id:
                self.link_join_requested = False
                self.link_waiting = False
                self.link_session_id = None
                self.link_slot = None
                self.link_player_count = 0
                self.link_frames.clear()
                self.link_failed = True
                print(f"Cable Club session ended: {message.get('reason', 'link closed')}.")
        elif kind in ("link_left", "link_frame_ack"):
            pass
        elif kind == "error":
            raise BridgeError(f"world server error: {message.get('code')} - {message.get('message')}")

    def request_link(self, link_type: int) -> None:
        if self.link_join_requested or self.link_session_id is not None:
            return
        self._send({"type": "link_join", "linkType": link_type})
        self.link_join_requested = True
        self.link_waiting = True
        self.link_type = link_type
        self.link_failed = False
        print(f"Waiting for a Cable Club partner (link type 0x{link_type:04X}).")

    def send_link_frame(self, session_id: str, sequence: int, words: list[int]) -> None:
        self._send({
            "type": "link_frame",
            "sessionId": session_id,
            "seq": sequence,
            "words": words,
        })

    def leave_link(self) -> None:
        if self.link_join_requested or self.link_session_id is not None:
            self._send({"type": "link_leave"})
        self.link_join_requested = False
        self.link_waiting = False
        self.link_session_id = None
        self.link_type = None
        self.link_slot = None
        self.link_player_count = 0
        self.link_frames.clear()

    def send_move(self, state: tuple[int, ...]) -> None:
        self.move_sequence += 1
        if self.move_sequence > 0x7FFFFFFF:
            self.move_sequence = 1
        self._send({
            "type": "move", "seq": self.move_sequence,
            "mapGroup": state[3], "mapNum": state[4],
            "x": state[5], "y": state[6], "facing": state[2],
        })

    def heartbeat_if_due(self) -> None:
        now = time.monotonic()
        if now - self.last_heartbeat >= 5.0:
            self._send({"type": "heartbeat"})
            self.last_heartbeat = now

    def close(self) -> None:
        if self.sock is not None:
            try:
                if self.link_join_requested or self.link_session_id is not None:
                    self._send({"type": "link_leave"})
                self._send({"type": "leave"})
            except OSError:
                pass
            self.sock.close()
            self.sock = None


def local_snapshot_changed(sequence: int, previous_sequence: int,
                           state: tuple[int, ...], previous_state: tuple[int, ...] | None) -> bool:
    """Detect new snapshots even when the GBA sequence counter has reset."""
    return not (sequence & 1) and (
        sequence != previous_sequence or state != previous_state
    )


def player_hash(player_id: str) -> int:
    return int.from_bytes(hashlib.sha256(player_id.encode("utf-8")).digest()[:4], "little")


def encode_player(player: dict[str, Any] | None) -> bytes:
    if not player:
        return PLAYER_STATE.pack(0, 0, 1, 0, 0, 0, 0, 0, 0)
    return PLAYER_STATE.pack(
        1,
        int(player.get("gender", 0)) & 0xFF,
        int(player.get("facing", 1)) & 0xFF,
        int(player.get("mapGroup", 0)) & 0xFF,
        int(player.get("mapNum", 0)) & 0xFF,
        int(player.get("x", 0)) & 0xFF,
        int(player.get("y", 0)) & 0xFF,
        0,
        player_hash(str(player.get("playerId", ""))),
    )


def assign_remote_slots(players: dict[str, dict[str, Any]], local_player_id: str,
                        previous: dict[str, int] | None = None) -> dict[str, int]:
    """Keep slots stable while possible; use the lowest free remote slots for newcomers."""
    previous = previous or {}
    active_ids = sorted(pid for pid in players if pid != local_player_id)
    assigned: dict[str, int] = {}
    for pid in active_ids:
        slot = previous.get(pid)
        if slot in range(REMOTE_PLAYER_COUNT) and slot not in assigned.values():
            assigned[pid] = slot
    for pid in active_ids:
        if pid not in assigned:
            free = next((slot for slot in range(REMOTE_PLAYER_COUNT) if slot not in assigned.values()), None)
            if free is not None:
                assigned[pid] = free
    return assigned


def publish_remote_states(gdb: GDBRemote, mailbox_address: int,
                          players: dict[str, dict[str, Any]], local_player_id: str,
                          previous_slots: dict[str, int] | None = None) -> dict[str, int]:
    slots = assign_remote_slots(players, local_player_id, previous_slots)
    states = [b"\0" * PLAYER_STATE.size for _ in range(REMOTE_PLAYER_COUNT)]
    for player_id, slot in slots.items():
        states[slot] = encode_player(players[player_id])
    header = gdb.read_memory(mailbox_address, MAILBOX_HEADER.size)
    magic, version, size, local_seq, remote_seq = MAILBOX_HEADER.unpack(header)
    if magic != MAILBOX_MAGIC or version != MAILBOX_VERSION or size != MAILBOX_SIZE:
        raise BridgeError("FireRed mailbox signature/version/size does not match this bridge")
    if remote_seq & 1:
        remote_seq += 1
    gdb.write_memory(mailbox_address + REMOTE_SEQUENCE_OFFSET, struct.pack("<I", remote_seq + 1))
    gdb.write_memory(mailbox_address + REMOTE_STATES_OFFSET, b"".join(states))
    gdb.write_memory(mailbox_address + REMOTE_SEQUENCE_OFFSET, struct.pack("<I", remote_seq + 2))
    return slots


def process_link_mailbox(gdb: GDBRemote, mailbox_address: int, world: WorldConnection) -> None:
    header = gdb.read_memory(mailbox_address, LINK_MAILBOX_HEADER.size)
    (
        magic, version, size, game_flags, bridge_flags, requested_link_type,
        player_slot, player_count, tx_write, tx_read, rx_write, rx_read,
        session_generation,
    ) = LINK_MAILBOX_HEADER.unpack(header)
    if (
        magic != LINK_MAILBOX_MAGIC
        or version != LINK_MAILBOX_VERSION
        or size != LINK_MAILBOX_SIZE
    ):
        raise MailboxNotReady("FireRed link mailbox not initialized; waiting for the overworld")

    if world.sock is None:
        return

    # A new ROM-side generation means CloseLink/OpenLink happened again. End
    # any stale server session before matching this new Cable Club activity.
    if world.link_generation is None:
        world.link_generation = session_generation
    elif session_generation != world.link_generation:
        if world.link_join_requested or world.link_session_id is not None:
            world.leave_link()
        world.link_failed = False
        world.link_generation = session_generation

    # The bridge is the sole writer of bridgeFlags and the player assignment.
    if not bridge_flags & LINK_BRIDGE_CONNECTED:
        bridge_flags |= LINK_BRIDGE_CONNECTED
    # Toggle on every successful bridge poll. A restored CONNECTED bit alone
    # is not proof that the desktop bridge is still alive.
    bridge_flags ^= LINK_BRIDGE_HEARTBEAT

    if not game_flags & LINK_GAME_JOIN_REQUESTED:
        if world.link_join_requested or world.link_session_id is not None:
            world.leave_link()
        world.link_failed = False
        bridge_flags &= ~(
            LINK_BRIDGE_WAITING
            | LINK_BRIDGE_SESSION_READY
            | LINK_BRIDGE_SESSION_FAILED
        )
        gdb.write_memory(mailbox_address + 18, b"\xFF\x00")
    elif world.link_failed:
        bridge_flags &= ~(LINK_BRIDGE_WAITING | LINK_BRIDGE_SESSION_READY)
        bridge_flags |= LINK_BRIDGE_SESSION_FAILED
    else:
        if not world.link_join_requested and world.link_session_id is None:
            bridge_flags &= ~(
                LINK_BRIDGE_WAITING
                | LINK_BRIDGE_SESSION_READY
                | LINK_BRIDGE_SESSION_FAILED
            )
            world.request_link(requested_link_type)

        if world.link_session_id is not None and world.link_slot is not None:
            gdb.write_memory(
                mailbox_address + 18,
                bytes((world.link_slot & 0xFF, world.link_player_count & 0xFF)),
            )
            bridge_flags &= ~LINK_BRIDGE_WAITING
            bridge_flags |= LINK_BRIDGE_SESSION_READY
        elif world.link_waiting:
            bridge_flags &= ~LINK_BRIDGE_SESSION_READY
            bridge_flags |= LINK_BRIDGE_WAITING

    gdb.write_memory(mailbox_address + 12, struct.pack("<I", bridge_flags))

    # Drain game-produced frames to the world server. TCP preserves order; the
    # server reassembles the same frame sequence from every participant.
    if world.link_session_id is not None:
        while tx_read < tx_write:
            packet_address = (
                mailbox_address
                + LINK_TX_OFFSET
                + (tx_read % LINK_QUEUE_CAPACITY) * LINK_TX_PACKET.size
            )
            words = LINK_TX_PACKET.unpack(
                gdb.read_memory(packet_address, LINK_TX_PACKET.size)
            )
            # Every successfully published TX ring entry is one consecutive
            # FireRed frame; the ring read counter therefore supplies its seq.
            world.send_link_frame(world.link_session_id, tx_read + 1, list(words))
            world.link_tx_frames = getattr(world, "link_tx_frames", 0) + 1
            tx_command_counts = getattr(world, "link_tx_commands", None)
            if tx_command_counts is None:
                tx_command_counts = {}
                world.link_tx_commands = tx_command_counts
            increment_link_command_count(tx_command_counts, words[0])
            tx_read += 1
            gdb.write_memory(mailbox_address + 24, struct.pack("<I", tx_read))

    # Publish complete cable frames from the server into the ROM's receive ring.
    while world.link_frames and rx_write - rx_read < LINK_QUEUE_CAPACITY:
        frame = world.link_frames[0]
        if frame.get("sessionId") != world.link_session_id:
            world.link_frames.pop(0)
            continue
        commands = frame.get("commands")
        frame_players = int(frame.get("playerCount", 0))
        if (
            not isinstance(commands, list)
            or frame_players < 2
            or frame_players > 4
            or len(commands) != frame_players
        ):
            raise BridgeError("world server sent an invalid Cable Club frame")
        world.link_rx_total_frames = getattr(world, "link_rx_total_frames", 0) + 1
        rx_command_counts = getattr(world, "link_rx_commands", None)
        if rx_command_counts is None or len(rx_command_counts) != 4:
            rx_command_counts = [{} for _ in range(4)]
            world.link_rx_commands = rx_command_counts
        for slot in range(frame_players):
            increment_link_command_count(rx_command_counts[slot], commands[slot][0])

        flattened: list[int] = []
        for slot in range(4):
            words = commands[slot] if slot < frame_players else [0] * 8
            if not isinstance(words, list) or len(words) != 8:
                raise BridgeError("world server sent a malformed player command frame")
            for word in words:
                if not isinstance(word, int) or not 0 <= word <= 0xFFFF:
                    raise BridgeError("world server sent a command word outside the GBA range")
                flattened.append(word)
        # FireRed's physical cable receiver only queues a completed transfer
        # when at least one player sent a non-zero command word.
        if not any(flattened):
            # Count idle frames separately: they are intentionally omitted from
            # the ROM RX ring, so TX and non-empty RX totals are not comparable.
            world.link_rx_idle_frames = getattr(world, "link_rx_idle_frames", 0) + 1
            world.link_frames.pop(0)
            continue
        packet = LINK_RX_PACKET.pack(*flattened)
        packet_address = (
            mailbox_address
            + LINK_RX_OFFSET
            + (rx_write % LINK_QUEUE_CAPACITY) * LINK_RX_PACKET.size
        )
        gdb.write_memory(packet_address, packet)
        rx_write += 1
        gdb.write_memory(mailbox_address + 28, struct.pack("<I", rx_write))
        # Only dequeue the network frame after the EWRAM ring accepted it.
        world.link_frames.pop(0)
        world.link_rx_frames = getattr(world, "link_rx_frames", 0) + 1

    world.link_tx_pending = max(0, tx_write - tx_read)
    world.link_rx_pending = max(0, rx_write - rx_read)


def read_local_state(gdb: GDBRemote, mailbox_address: int) -> tuple[int, tuple[int, ...]]:
    data = gdb.read_memory(mailbox_address, MAILBOX_SIZE)
    magic, version, size, local_seq, remote_seq = MAILBOX_HEADER.unpack_from(data)
    if magic != MAILBOX_MAGIC or version != MAILBOX_VERSION or size != MAILBOX_SIZE:
        raise MailboxNotReady("FireRed mailbox not initialized; waiting for the overworld")
    if local_seq & 1:
        return local_seq, (0,) * 9
    state = PLAYER_STATE.unpack_from(data, LOCAL_STATE_OFFSET)
    # Re-read the sequence to avoid forwarding a partially updated local record.
    sequence_after = struct.unpack("<I", gdb.read_memory(mailbox_address + 8, 4))[0]
    if local_seq != sequence_after or sequence_after & 1:
        return sequence_after, (0,) * 9
    # The ROM sets this reserved bit only after its current local trainer
    # sprite exists. Ignore an active record restored from an older save-state.
    if not state[0] or not (state[7] & LOCAL_STATE_READY):
        return local_seq, (0,) * 9
    return local_seq, state


def run(args: argparse.Namespace) -> None:
    mailbox_address = args.mailbox_address or parse_map_symbol(args.map_file)
    link_mailbox_address = args.link_mailbox_address or parse_map_symbol(args.map_file, "gNetplayLinkMailbox")
    print(f"FireRed mailbox: 0x{mailbox_address:08X} ({MAILBOX_SIZE} bytes)")
    print(f"FireRed link mailbox: 0x{link_mailbox_address:08X} ({LINK_MAILBOX_SIZE} bytes)")
    print(f"mGBA GDB: {args.gdb_host}:{args.gdb_port}")
    print(f"World server: {args.world_host}:{args.world_port} / {args.world}")

    def make_world(link_failed: bool = False) -> WorldConnection:
        connection = WorldConnection(args.world_host, args.world_port, args.world,
                                     args.trainer_name, args.gender, Path(args.identity_file))
        connection.link_failed = link_failed
        connection.connect()
        print(f"Connected to world as {args.trainer_name!r}; identity saved locally.")
        return connection

    # A bridge is not itself a player. Only advertise a player while the
    # corresponding emulator is connected and its FireRed overworld mailbox
    # reports an active local trainer. This prevents an orphaned bridge from
    # keeping an old trainer visible after its emulator/GDB connection drops.
    world: WorldConnection | None = None
    gdb: GDBRemote | None = None
    last_local_sequence = -1
    last_local_state: tuple[int, ...] | None = None
    slot_map: dict[str, int] = {}
    last_remote_signature: tuple[Any, ...] | None = None
    last_remote_publish = 0.0
    last_snapshot = 0.0
    last_mailbox_wait_notice = 0.0
    pending_link_failure = False

    def release_world_presence() -> None:
        nonlocal world, pending_link_failure, slot_map, last_remote_signature, last_snapshot
        nonlocal last_local_sequence, last_local_state
        if world is None:
            return
        pending_link_failure = pending_link_failure or (
            world.link_join_requested
            or world.link_session_id is not None
            or world.link_failed
        )
        world.close()
        world = None
        slot_map = {}
        last_remote_signature = None
        last_snapshot = 0.0
        # A resumed world session must publish the current emulator position
        # immediately rather than reusing the server's persisted old position.
        last_local_sequence = -1
        last_local_state = None

    try:
        while True:
            # Connect to the emulator first. A bridge with no live GDB session
            # must not keep a stale server-side player presence alive.
            if gdb is None:
                try:
                    gdb = GDBRemote(args.gdb_host, args.gdb_port)
                    gdb.resume()
                    print("Connected to mGBA GDB server; game execution resumed.")
                    last_local_sequence = -1
                    last_local_state = None
                    last_remote_publish = 0.0
                except OSError:
                    release_world_presence()
                    time.sleep(1.0)
                    continue

            try:
                try:
                    local_sequence, local_state = read_local_state(gdb, mailbox_address)
                except MailboxNotReady as error:
                    release_world_presence()
                    last_local_sequence = -1
                    last_local_state = None
                    now = time.monotonic()
                    if now - last_mailbox_wait_notice >= 5.0:
                        print(f"Waiting for FireRed mailbox: {error}", file=sys.stderr)
                        last_mailbox_wait_notice = now
                    time.sleep(max(0.1, args.poll_interval))
                    continue

                # A valid mailbox with no active trainer (title screen, loading,
                # or a reset) is not an online overworld player either.
                if not local_state[0]:
                    release_world_presence()
                    last_local_sequence = -1
                    last_local_state = None
                    time.sleep(max(0.1, args.poll_interval))
                    continue
            except (OSError, BridgeError, ValueError, json.JSONDecodeError) as error:
                print(f"mGBA bridge issue: {error}", file=sys.stderr)
                release_world_presence()
                if gdb is not None:
                    gdb.close()
                    gdb = None
                last_local_sequence = -1
                last_local_state = None
                time.sleep(1.0)
                continue

            # Only now, with a live emulator and an active trainer, join the
            # world and make this player visible to other clients.
            if world is None:
                while True:
                    try:
                        world = make_world(link_failed=pending_link_failure)
                        pending_link_failure = False
                        break
                    except OSError as error:
                        print(f"World server is not reachable yet: {error}; retrying in 2 seconds.", file=sys.stderr)
                        time.sleep(2.0)

            now = time.monotonic()
            try:
                world.poll()
                world.heartbeat_if_due()
                if now - last_snapshot > 10.0:
                    world._send({"type": "snapshot"})
                    last_snapshot = now

                if local_snapshot_changed(local_sequence, last_local_sequence,
                                          local_state, last_local_state):
                    last_local_sequence = local_sequence
                    if local_state != last_local_state:
                        world.send_move(local_state)
                        last_local_state = local_state

                signature = tuple(sorted(
                    (pid, p.get("mapGroup"), p.get("mapNum"), p.get("x"), p.get("y"), p.get("facing"), p.get("gender"))
                    for pid, p in world.players.items()
                ))
                if signature != last_remote_signature or now - last_remote_publish >= 1.0:
                    slot_map = publish_remote_states(gdb, mailbox_address, world.players,
                                                     world.player_id, slot_map)
                    last_remote_signature = signature
                    last_remote_publish = now

                process_link_mailbox(gdb, link_mailbox_address, world)
                if world.link_session_id is not None and now - world.link_last_diag >= 2.0:
                    print(
                        "Cable Club traffic: "
                        f"sent={world.link_tx_frames} frames "
                        f"(pending {world.link_tx_pending}), "
                        f"received={world.link_rx_total_frames} server frames "
                        f"({world.link_rx_frames} non-empty, "
                        f"{world.link_rx_idle_frames} idle skipped; "
                        f"pending {world.link_rx_pending}), "
                        f"server_queue={len(world.link_frames)}."
                    )
                    tx_command_counts = getattr(world, "link_tx_commands", {})
                    rx_command_counts = getattr(world, "link_rx_commands", [{} for _ in range(4)])
                    rx_summary = "; ".join(
                        f"slot {slot + 1}: {format_link_command_counts(rx_command_counts[slot])}"
                        for slot in range(world.link_player_count)
                    )
                    local_slot = world.link_slot + 1 if world.link_slot is not None else "?"
                    print(
                        f"Cable Club commands: TX slot {local_slot}: "
                        f"{format_link_command_counts(tx_command_counts)}; RX {rx_summary}."
                    )
                    world.link_last_diag = now
                time.sleep(max(0.01, args.poll_interval))
            except (OSError, BridgeError, ValueError, json.JSONDecodeError) as error:
                print(f"World/GDB bridge issue: {error}", file=sys.stderr)
                release_world_presence()
                time.sleep(0.5)
    except KeyboardInterrupt:
        print("Stopping bridge.")
    finally:
        if gdb is not None:
            gdb.close()
        if world is not None:
            world.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--map-file", help="FireRed GNU ld map file containing gNetplayMailbox")
    parser.add_argument("--mailbox-address", type=lambda value: int(value, 0), help="override mailbox address from map file")
    parser.add_argument("--link-mailbox-address", type=lambda value: int(value, 0), help="override link mailbox address from map file")
    parser.add_argument("--gdb-host", default="127.0.0.1")
    parser.add_argument("--gdb-port", type=int, default=2345)
    parser.add_argument("--world-host", default="127.0.0.1")
    parser.add_argument("--world-port", type=int, default=8765)
    parser.add_argument("--world", default="kanto")
    parser.add_argument("--trainer-name", required=True)
    parser.add_argument("--gender", type=int, choices=(0, 1), default=0)
    parser.add_argument("--identity-file", default=str(Path.home() / ".firered-netplay-identity.json"))
    parser.add_argument("--poll-interval", type=float, default=0.1)
    args = parser.parse_args()
    if not args.map_file and (
        args.mailbox_address is None or args.link_mailbox_address is None
    ):
        parser.error("provide --map-file or both mailbox address overrides")
    if not 0.01 <= args.poll_interval <= 1.0:
        parser.error("--poll-interval must be between 0.01 and 1.0 seconds")
    run(args)


if __name__ == "__main__":
    main()
