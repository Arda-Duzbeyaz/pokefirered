#!/usr/bin/env python3
"""Bridge FireRed's EWRAM mailbox to the 20-player world server via mGBA GDB.

This is a development adapter. It expects mGBA's local GDB server to be enabled
on 127.0.0.1:2345 and a ROM map file containing the gNetplayMailbox symbol.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import socket
import ssl
import struct
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

MAILBOX_MAGIC = 0x4B4E544F
MAILBOX_VERSION = 4
MAILBOX_HEADER = struct.Struct("<IHHII")
PLAYER_STATE = struct.Struct("<8BI")
REMOTE_PLAYER_COUNT = 3  # Presence v4 retains its three original slots.
ROSTER_PEERS = 19
ROSTER_HEADER = struct.pack("<IHH", 0x54534F52, 1, 420)
ROSTER_FOCUS = 388
BATTLE_BYTES = 28
LOCAL_STATE_READY = 1 << 0
NETPLAY_STATE_FLAGS = (1 << 1) | (1 << 2)
DIRECT_MAILBOX_MAGIC = 0x444C4E54
DIRECT_MAILBOX = struct.Struct("<10I")
DIRECT_EVENTS = {"direct_offer": 1, "direct_ready": 2, "direct_closed": 3, "direct_sent": 4}
DIRECT_ACTIVITIES = {"battle": 1, "trade": 2}
MAILBOX_SIZE = MAILBOX_HEADER.size + PLAYER_STATE.size * (1 + REMOTE_PLAYER_COUNT)
LOCAL_STATE_OFFSET = MAILBOX_HEADER.size
REMOTE_SEQUENCE_OFFSET = 12
REMOTE_STATES_OFFSET = MAILBOX_HEADER.size + PLAYER_STATE.size

LINK_MAILBOX_MAGIC = 0x4B4C4E54
LINK_MAILBOX_VERSION = 6
LINK_QUEUE_CAPACITY = 16
MAX_PENDING_LINK_FRAMES = 64
# Stay below the server's 64-frame reassembly window when emulators run
# at different speeds. A returned cable frame grants one more send credit.
LINK_SEND_WINDOW = 16
MOVE_INTERVAL = 0.035
MAX_WORLD_LINE = 16384
LINK_GAME_JOIN_REQUESTED = 1 << 0
LINK_GAME_SAVING = 1 << 1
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


class MailboxBusy(BridgeError):
    """The ROM is concurrently publishing a state. Retry without leaving."""


class GDBError(BridgeError):
    """The emulator connection must be opened again."""


def checksum(payload: bytes) -> int:
    return sum(payload) & 0xFF


def encode_packet(payload: bytes) -> bytes:
    return b"$" + payload + b"#" + f"{checksum(payload):02x}".encode("ascii")


def parse_map_symbol(map_path: str | Path, symbol: str = "gNetplayMailbox") -> int:
    """Read a GNU ld map symbol address from a FireRed link map."""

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
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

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
                raise GDBError(
                    f"unexpected acknowledgement to GDB continue command: {acknowledgement!r}"
                )
        except OSError as error:
            raise GDBError("mGBA did not acknowledge the GDB continue command") from error

    def _recv_exact(self, count: int) -> bytes:
        chunks = bytearray()
        while len(chunks) < count:
            part = self.sock.recv(count - len(chunks))
            if not part:
                raise GDBError("mGBA GDB connection closed")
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
            raise GDBError(f"bad GDB response checksum: expected {expected:02x}, got {actual:02x}")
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
                raise GDBError(f"unexpected GDB acknowledgement: {first!r}")
            if first == b"$":
                # In no-ack mode the response packet follows immediately; do not
                # send an ACK byte that could be mistaken for the next command.
                return self._recv_packet(marker_consumed=True, acknowledge=False).decode("ascii")
            return self._recv_packet().decode("ascii")
        except OSError as error:
            raise GDBError(f"mGBA GDB command failed: {error}") from error

    def read_memory(self, address: int, size: int) -> bytes:
        response = self.command(f"m{address:x},{size:x}")
        if response.startswith("E"):
            raise GDBError(f"mGBA rejected memory read at 0x{address:08X}: {response}")
        try:
            data = bytes.fromhex(response)
        except ValueError as error:
            raise GDBError(f"invalid GDB memory response: {response[:80]}") from error
        if len(data) != size:
            raise GDBError(f"short GDB memory read: wanted {size}, received {len(data)}")
        return data

    def write_memory(self, address: int, data: bytes) -> None:
        response = self.command(f"M{address:x},{len(data):x}:{data.hex()}")
        if response != "OK":
            raise GDBError(f"mGBA rejected memory write at 0x{address:08X}: {response}")


class WorldConnection:
    def __init__(self, host: str, port: int, world: str, trainer_name: str,
                 gender: int, identity_file: Path, tls: ssl.SSLContext | None = None,
                 join_code: str | None = None):
        self.host = host
        self.port = port
        self.world = world
        self.trainer_name = trainer_name
        self.gender = gender
        self.identity_file = identity_file
        self.tls = tls
        self.join_code = join_code
        self.sock: socket.socket | None = None
        self.rx = bytearray()
        self.player_id: str | None = None
        self.resume_token: str | None = None
        self.players: dict[str, dict[str, Any]] = {}
        self.move_sequence = 0
        self.last_heartbeat = 0.0
        self.direct_command_seq: int | None = None
        self.direct_event: tuple[int, int, int, int] | None = None
        self.link_join_requested = False
        self.link_request_id = 0
        self.link_waiting = False
        self.link_session_id: str | None = None
        self.link_type: int | None = None
        self.link_slot: int | None = None
        self.link_player_count = 0
        self.link_frames: list[dict[str, Any]] = []
        self.link_failed = False
        self.link_ending = False
        self.link_saving = False
        self.link_last_frame = 0
        self.link_tx_cursor = 0
        self.link_rx_cursor = 0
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

    def connect(self, initial_state: tuple[int, ...] | None = None) -> None:
        identity: dict[str, Any] = {}
        if self.identity_file.exists():
            try:
                saved = json.loads(self.identity_file.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    identity = saved
            except (OSError, json.JSONDecodeError):
                identity = {}

        # A server database may have been reset while a desktop identity file
        # survived. In that case the old resume token is no longer recognised.
        # Discard only that stale identity and retry once as a new trainer.
        for attempt in range(2):
            self.sock = socket.create_connection((self.host, self.port), timeout=5)
            # Send short cable commands immediately, including over TLS.
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            if self.tls is not None:
                self.sock = self.tls.wrap_socket(self.sock, server_hostname=self.host)
            self.sock.settimeout(5)
            self.rx.clear()
            hello: dict[str, Any] = {
                "type": "hello", "protocol": 1, "world": self.world,
                "trainer": {"name": self.trainer_name, "gender": self.gender},
            }
            if self.join_code is not None:
                hello["joinCode"] = self.join_code
            if initial_state is not None:
                hello["initialState"] = self.move_fields(initial_state)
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

        self.supports_view = welcome.get("battleViewBytes") == BATTLE_BYTES
        self.last_view = ""
        self.player_id = welcome["playerId"]
        self.resume_token = welcome["resumeToken"]
        self.players = {p["playerId"]: p for p in welcome.get("players", []) if p.get("online", True)}
        self.identity_file.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False,
                                         dir=self.identity_file.parent) as identity_file:
            temporary_identity = Path(identity_file.name)
            json.dump({
                "world": self.world,
                "playerId": self.player_id,
                "resumeToken": self.resume_token,
            }, identity_file, indent=2)
        try:
            os.replace(temporary_identity, self.identity_file)
        finally:
            temporary_identity.unlink(missing_ok=True)
        self.last_heartbeat = time.monotonic()

    def _send(self, message: dict[str, Any]) -> None:
        if self.sock is None:
            raise BridgeError("world server is not connected")
        payload = json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\n"
        self.sock.sendall(payload)

    @staticmethod
    def _decode_message(line: bytes) -> dict[str, Any]:
        if len(line) > MAX_WORLD_LINE:
            raise BridgeError("world server sent an oversized message")
        message = json.loads(line.decode("utf-8"))
        if not isinstance(message, dict):
            raise BridgeError("world server sent a non-object message")
        return message

    def _read_message(self) -> dict[str, Any]:
        assert self.sock is not None
        # Preserve any complete messages received in the same TCP read as the
        # welcome packet; poll() will consume them immediately after connect.
        while b"\n" not in self.rx:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise BridgeError("world server closed the connection")
            self.rx.extend(chunk)
            if len(self.rx) > MAX_WORLD_LINE and b"\n" not in self.rx:
                raise BridgeError("world server sent an oversized message")
        line, _, remainder = self.rx.partition(b"\n")
        self.rx = bytearray(remainder)
        return self._decode_message(line)

    def poll(self) -> list[dict[str, Any]]:
        if self.sock is None:
            raise BridgeError("world server is not connected")
        messages: list[dict[str, Any]] = []
        self.sock.setblocking(False)
        try:
            # Bound each poll even when the peer can fill the socket faster
            # than the bridge can read it.
            for _ in range(16):
                try:
                    chunk = self.sock.recv(MAX_WORLD_LINE)
                except (BlockingIOError, ssl.SSLWantReadError):
                    break
                if not chunk:
                    raise BridgeError("world server disconnected")
                self.rx.extend(chunk)
        finally:
            self.sock.settimeout(2)
        while b"\n" in self.rx:
            line, _, remainder = self.rx.partition(b"\n")
            self.rx = bytearray(remainder)
            if line:
                message = self._decode_message(line)
                messages.append(message)
                self._apply_message(message)
        if len(self.rx) > MAX_WORLD_LINE:
            raise BridgeError("world server sent an oversized message")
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
        elif kind in DIRECT_EVENTS:
            peer = message.get("peer", {}).get("playerId")
            self.direct_event = (
                DIRECT_EVENTS[kind], int(message["token"]),
                DIRECT_ACTIVITIES.get(message.get("activity"), 0),
                player_hash(peer) if peer else 0,
            )
        elif kind in ("link_waiting", "link_ready", "link_join_failed") and (
            not self.link_join_requested
            or message.get("requestId") not in (None, self.link_request_id)
        ):
            return
        elif kind == "link_waiting":
            self.link_join_requested = True
            self.link_waiting = True
            self.link_type = int(message.get("linkType", 0))
        elif kind == "link_join_failed":
            self.link_waiting = False
            self.link_failed = True
            print(f"Cable Club could not continue: {message.get('reason', 'link join failed')}.")
        elif kind == "link_ready":
            self.link_join_requested = True
            self.link_waiting = False
            self.link_session_id = str(message["sessionId"])
            self.link_type = int(message["linkType"])
            self.link_slot = int(message["playerSlot"])
            self.link_player_count = int(message["playerCount"])
            self.link_frames.clear()
            self.link_failed = False
            self.link_ending = False
            self.link_saving = False
            self.link_last_frame = 0
            self.link_tx_cursor = 0
            self.link_rx_cursor = 0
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
                if message.get("seq") != self.link_last_frame + 1:
                    raise BridgeError("world server sent Cable Club frames out of order")
                if len(self.link_frames) >= MAX_PENDING_LINK_FRAMES:
                    raise BridgeError("incoming Cable Club frame queue overflow")
                self.link_last_frame += 1
                self.link_frames.append(message)
        elif kind == "link_end":
            if message.get("sessionId") == self.link_session_id:
                # The other ROM can close after consuming its final CLOSE
                # command while our copy of that command is still queued.
                self.link_ending = True
                print(f"Cable Club session ended: {message.get('reason', 'link closed')}.")
        elif kind in ("link_left", "link_frame_ack"):
            pass
        elif kind == "error":
            raise BridgeError(f"world server error: {message.get('code')} - {message.get('message')}")

    def request_link(self, link_type: int, direct_token: int = 0) -> None:
        if self.link_join_requested or self.link_session_id is not None:
            return
        self.link_request_id += 1
        message = {"type": "link_join", "linkType": link_type, "requestId": self.link_request_id}
        if direct_token:
            message["directToken"] = direct_token
        self._send(message)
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

    def set_link_saving(self, saving: bool) -> None:
        if saving != self.link_saving:
            self._send({"type": "link_saving", "sessionId": self.link_session_id, "saving": saving})
            self.link_saving = saving

    def leave_link(self) -> None:
        if not self.link_ending and (self.link_join_requested or self.link_session_id is not None):
            self._send({"type": "link_leave"})
        self.link_join_requested = False
        self.link_ending = False
        self.link_waiting = False
        self.link_session_id = None
        self.link_type = None
        self.link_slot = None
        self.link_player_count = 0
        self.link_frames.clear()

    @staticmethod
    def move_fields(state: tuple[int, ...]) -> dict[str, int]:
        return {
            "mapGroup": state[3], "mapNum": state[4],
            "x": state[5], "y": state[6], "facing": state[2],
            "flags": state[7] & NETPLAY_STATE_FLAGS,
        }

    def send_move(self, state: tuple[int, ...]) -> None:
        self.move_sequence += 1
        if self.move_sequence > 0x7FFFFFFF:
            self.move_sequence = 1
        self._send({
            "type": "move", "seq": self.move_sequence,
            **self.move_fields(state),
        })

    def heartbeat_if_due(self) -> None:
        now = time.monotonic()
        if now - self.last_heartbeat >= 5.0:
            self._send({"type": "heartbeat"})
            self.last_heartbeat = now

    def close(self) -> None:
        if self.sock is not None:
            try:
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
        int(player.get("flags", 0)) & NETPLAY_STATE_FLAGS,
        player_hash(str(player.get("playerId", ""))),
    )


def assign_remote_slots(players: dict[str, dict[str, Any]], local_player_id: str,
                        previous: dict[str, int] | None = None,
                        capacity: int = REMOTE_PLAYER_COUNT) -> dict[str, int]:
    """Keep slots stable while possible; use the lowest free remote slots for newcomers."""
    previous = previous or {}
    active_ids = sorted(pid for pid in players if pid != local_player_id and players[pid].get("online", True))
    assigned: dict[str, int] = {}
    for pid in active_ids:
        slot = previous.get(pid)
        if slot in range(capacity) and slot not in assigned.values():
            assigned[pid] = slot
    for pid in active_ids:
        if pid not in assigned:
            free = next((slot for slot in range(capacity) if slot not in assigned.values()), None)
            if free is not None:
                assigned[pid] = free
    return assigned


def publish_remote_states(gdb: GDBRemote, mailbox_address: int,
                          players: dict[str, dict[str, Any]], local_player_id: str,
                          previous_slots: dict[str, int] | None = None,
                          roster_address: int | None = None, focus: int = 0) -> dict[str, int]:
    extended = roster_address is not None and gdb.read_memory(roster_address, 8) == ROSTER_HEADER
    capacity = ROSTER_PEERS if extended else REMOTE_PLAYER_COUNT
    slots = assign_remote_slots(players, local_player_id, previous_slots, capacity)
    states = [bytes(PLAYER_STATE.size) for _ in range(capacity)]
    extension = bytearray(ROSTER_FOCUS - 8)
    extension[0] = len(slots) + 1
    for player_id, slot in slots.items():
        player = players[player_id]
        states[slot] = encode_player(player)
        if extended:
            tag = str(player.get("tag", player.get("name", ""))).encode("ascii", "replace")
            identity = player_hash(player_id)
            colour = int(player.get("colour", identity % 20)) % 20
            view = player.get("battleView", "")
            if isinstance(view, str) and re.fullmatch(r"[0-9a-f]{56}", view):
                colour |= 0x80
                if identity == focus and focus:
                    struct.pack_into("<I28s", extension, 348, focus, bytes.fromhex(view))
            struct.pack_into("<7sB", extension, 196 + slot * 8, tag, colour)
    header = gdb.read_memory(mailbox_address, MAILBOX_HEADER.size)
    magic, version, size, local_seq, remote_seq = MAILBOX_HEADER.unpack(header)
    if magic != MAILBOX_MAGIC or version != MAILBOX_VERSION or size != MAILBOX_SIZE:
        raise BridgeError("FireRed mailbox signature/version/size does not match this bridge")
    remote_seq = (remote_seq + (remote_seq & 1)) & 0xFFFFFFFF
    gdb.write_memory(mailbox_address + REMOTE_SEQUENCE_OFFSET, struct.pack("<I", remote_seq + 1))
    gdb.write_memory(mailbox_address + REMOTE_STATES_OFFSET, b"".join(states[:REMOTE_PLAYER_COUNT]))
    if extended:
        extension[4:196] = b"".join(states[REMOTE_PLAYER_COUNT:])
        # Leave the ROM-owned watch target and local battle record untouched.
        for offset in range(0, len(extension), 160):
            gdb.write_memory(roster_address + 8 + offset, bytes(extension[offset:offset + 160]))
    gdb.write_memory(mailbox_address + REMOTE_SEQUENCE_OFFSET, struct.pack("<I", (remote_seq + 2) & 0xFFFFFFFF))
    return slots


def process_direct_mailbox(gdb: GDBRemote, address: int, world: WorldConnection) -> None:
    magic, seq, action, arg, _, event_seq, *_ = DIRECT_MAILBOX.unpack(
        gdb.read_memory(address, DIRECT_MAILBOX.size)
    )
    if magic != DIRECT_MAILBOX_MAGIC:
        world.direct_command_seq = None
        return
    previous_seq = world.direct_command_seq
    world.direct_command_seq = seq
    if world.direct_event is not None or previous_seq is None:
        event = world.direct_event or (0, 0, 0, 0)
        gdb.write_memory(address + 20, struct.pack("<5I", (event_seq + 1) & 0xFFFFFFFF, *event))
        world.direct_event = None
    if previous_seq is None or seq <= previous_seq:
        return

    if action in (1, 2):
        targets = [id_ for id_ in world.players if player_hash(id_) == arg]
        if len(targets) == 1:
            world._send({"type": "direct_invite", "target": targets[0],
                         "activity": "battle" if action == 1 else "trade"})
        else:
            world.direct_event = (3, 0, 0, 0)
    elif action in (3, 4):
        world._send({"type": "direct_reply", "token": arg, "accept": action == 3})
    elif action == 5:
        world._send({"type": "direct_cancel", "token": arg})


def process_link_mailbox(gdb: GDBRemote, mailbox_address: int, world: WorldConnection,
                         direct_mailbox_address: int | None = None) -> None:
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
        if game_flags & LINK_GAME_JOIN_REQUESTED and world.link_session_id is None and (
            bridge_flags & LINK_BRIDGE_SESSION_READY or tx_write != 0 or rx_read != 0
        ):
            world.link_failed = True
    elif session_generation != world.link_generation:
        if world.link_join_requested or world.link_session_id is not None:
            world.leave_link()
        world.link_failed = False
        world.link_generation = session_generation

    # Save-states restore the ring cursors along with the ROM. The server's
    # sequence and the bridge's copy are still live and cannot be rolled back.
    if world.link_session_id is not None and (
        tx_read != world.link_tx_cursor
        or rx_write != world.link_rx_cursor
        or not 0 <= tx_write - tx_read <= LINK_QUEUE_CAPACITY
        or not 0 <= rx_write - rx_read <= LINK_QUEUE_CAPACITY
    ):
        world.leave_link()
        world.link_failed = True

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
        if (player_slot, player_count) != (0xFF, 0):
            gdb.write_memory(mailbox_address + 18, b"\xFF\x00")
    elif world.link_ending and not world.link_frames and rx_write == rx_read:
        world.leave_link()
        world.link_failed = True
        bridge_flags &= ~(LINK_BRIDGE_WAITING | LINK_BRIDGE_SESSION_READY)
        bridge_flags |= LINK_BRIDGE_SESSION_FAILED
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
            # The ROM writes the token before publishing the link request.
            # Read it after the link header so a newly opened direct session
            # cannot join the ordinary Cable Club queue by mistake.
            direct_token = (struct.unpack("<I", gdb.read_memory(direct_mailbox_address + 16, 4))[0]
                            if direct_mailbox_address is not None else 0)
            if direct_token:
                world.request_link(requested_link_type, direct_token)
            else:
                world.request_link(requested_link_type)

        if world.link_session_id is not None and world.link_slot is not None:
            if (player_slot, player_count) != (world.link_slot, world.link_player_count):
                gdb.write_memory(
                    mailbox_address + 18,
                    bytes((world.link_slot, world.link_player_count)),
                )
            bridge_flags &= ~LINK_BRIDGE_WAITING
            bridge_flags |= LINK_BRIDGE_SESSION_READY
        elif world.link_waiting:
            bridge_flags &= ~LINK_BRIDGE_SESSION_READY
            bridge_flags |= LINK_BRIDGE_WAITING

    gdb.write_memory(mailbox_address + 12, struct.pack("<I", bridge_flags))

    # Drain game-produced frames to the world server. TCP preserves order; the
    # server reassembles the same frame sequence from every participant.
    if world.link_session_id is not None and not world.link_ending:
        if world.link_type == 0x1144:
            world.set_link_saving(bool(game_flags & LINK_GAME_SAVING))
        tx_limit = min(tx_write, world.link_last_frame + LINK_SEND_WINDOW)
        while tx_read < tx_limit:
            ring_slot = tx_read % LINK_QUEUE_CAPACITY
            count = min(tx_limit - tx_read, LINK_QUEUE_CAPACITY - ring_slot)
            packet_address = mailbox_address + LINK_TX_OFFSET + ring_slot * LINK_TX_PACKET.size
            packets = gdb.read_memory(packet_address, count * LINK_TX_PACKET.size)
            for words in LINK_TX_PACKET.iter_unpack(packets):
                world.send_link_frame(world.link_session_id, tx_read + 1, list(words))
                world.link_tx_frames += 1
                increment_link_command_count(world.link_tx_commands, words[0])
                tx_read += 1
            gdb.write_memory(mailbox_address + 24, struct.pack("<I", tx_read))
            world.link_tx_cursor = tx_read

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
        flattened: list[int] = []
        for slot in range(4):
            words = commands[slot] if slot < frame_players else [0] * 8
            if not isinstance(words, list) or len(words) != 8:
                raise BridgeError("world server sent a malformed player command frame")
            for word in words:
                if not isinstance(word, int) or not 0 <= word <= 0xFFFF:
                    raise BridgeError("world server sent a command word outside the GBA range")
                flattened.append(word)
        for slot in range(frame_players):
            increment_link_command_count(rx_command_counts[slot], commands[slot][0])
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
        world.link_rx_cursor = rx_write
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
        raise MailboxBusy("FireRed is publishing its current trainer state")
    state = PLAYER_STATE.unpack_from(data, LOCAL_STATE_OFFSET)
    # Re-read the sequence to avoid forwarding a partially updated local record.
    sequence_after = struct.unpack("<I", gdb.read_memory(mailbox_address + 8, 4))[0]
    if local_seq != sequence_after or sequence_after & 1:
        raise MailboxBusy("FireRed trainer state changed during the mailbox read")
    # The ROM sets this reserved bit only after its current local trainer
    # sprite exists. Ignore an active record restored from an older save-state.
    if not state[0] or not (state[7] & LOCAL_STATE_READY):
        return local_seq, (0,) * 9
    return local_seq, state


def run(args: argparse.Namespace) -> None:
    poll_interval = args.poll_interval or 0.02
    battle_interval = args.poll_interval or 0.01
    mailbox_address = args.mailbox_address or parse_map_symbol(args.map_file)
    link_mailbox_address = args.link_mailbox_address or parse_map_symbol(args.map_file, "gNetplayLinkMailbox")
    roster_address = None
    direct_mailbox_address = None
    if args.map_file:
        try:
            direct_mailbox_address = parse_map_symbol(args.map_file, "gNetplayDirectMailbox")
            roster_address = parse_map_symbol(args.map_file, "gNetplayRoster")
        except BridgeError:
            pass  # Older builds expose only the presence and cable mailboxes.
    print(f"FireRed mailbox: 0x{mailbox_address:08X} ({MAILBOX_SIZE} bytes)")
    print(f"FireRed link mailbox: 0x{link_mailbox_address:08X} ({LINK_MAILBOX_SIZE} bytes)")
    print(f"mGBA GDB: {args.gdb_host}:{args.gdb_port}")
    print(f"World server: {args.world_host}:{args.world_port} / {args.world}")
    tls = ssl.create_default_context(cafile=args.tls_ca) if args.tls or args.tls_ca else None
    if tls is not None:
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
    join_code = args.join_code_file.read_text(encoding="utf-8-sig").strip() if args.join_code_file else None
    if join_code == "":
        raise BridgeError("join code file is empty")

    def make_world(state: tuple[int, ...], link_failed: bool) -> WorldConnection:
        connection = WorldConnection(args.world_host, args.world_port, args.world,
                                     args.trainer_name, args.gender, Path(args.identity_file),
                                     tls=tls, join_code=join_code)
        connection.link_failed = link_failed
        try:
            connection.connect(state)
        except (OSError, BridgeError, ValueError):
            connection.close()
            raise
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
    next_view = 0.0
    watch_target = 0
    last_snapshot = 0.0
    last_mailbox_wait_notice = 0.0
    next_world_attempt = 0.0
    next_move = 0.0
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
                    next_view = 0.0
                    watch_target = 0
                except (OSError, GDBError):
                    if gdb is not None:
                        gdb.close()
                        gdb = None
                    release_world_presence()
                    time.sleep(1.0)
                    continue

            try:
                try:
                    local_sequence, local_state = read_local_state(gdb, mailbox_address)
                except MailboxBusy:
                    time.sleep(poll_interval)
                    continue
                except MailboxNotReady as error:
                    release_world_presence()
                    last_local_sequence = -1
                    last_local_state = None
                    now = time.monotonic()
                    if now - last_mailbox_wait_notice >= 5.0:
                        print(f"Waiting for FireRed mailbox: {error}", file=sys.stderr)
                        last_mailbox_wait_notice = now
                    time.sleep(max(0.1, poll_interval))
                    continue

                # A valid mailbox with no active trainer (title screen, loading,
                # or a reset) is not an online overworld player either.
                if not local_state[0]:
                    release_world_presence()
                    last_local_sequence = -1
                    last_local_state = None
                    time.sleep(max(0.1, poll_interval))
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
                now = time.monotonic()
                if now < next_world_attempt:
                    time.sleep(max(0.1, poll_interval))
                    continue
                try:
                    world = make_world(local_state, link_failed=pending_link_failure)
                    pending_link_failure = False
                    last_local_state = local_state
                    next_move = 0.0
                except (OSError, BridgeError, ValueError) as error:
                    print(f"World connection issue: {error}; retrying in 2 seconds.", file=sys.stderr)
                    next_world_attempt = time.monotonic() + 2.0
                    continue

            now = time.monotonic()
            try:
                world.poll()
                process_link_mailbox(gdb, link_mailbox_address, world, direct_mailbox_address)
                world.heartbeat_if_due()
                if now - last_snapshot > 10.0:
                    world._send({"type": "snapshot"})
                    last_snapshot = now

                if now >= next_move and local_snapshot_changed(
                    local_sequence, last_local_sequence, local_state, last_local_state
                ):
                    last_local_sequence = local_sequence
                    if local_state != last_local_state:
                        world.send_move(local_state)
                        last_local_state = local_state
                        next_move = time.monotonic() + MOVE_INTERVAL

                if roster_address is not None and now >= next_view:
                    next_view = now + 0.1
                    if gdb.read_memory(roster_address, 8) == ROSTER_HEADER:
                        view = gdb.read_memory(roster_address + ROSTER_FOCUS, 4 + BATTLE_BYTES)
                        watch_target = struct.unpack_from("<I", view)[0]
                        data = view[4:].hex() if view[4] in (2, 4) else ""
                        if world.supports_view and data != world.last_view:
                            world._send({"type": "battle_view", "data": data})
                            world.last_view = data
                # Keep publishing this game's battle view. During a link battle
                # the field sprites are hidden, so avoid writing a full roster
                # over GDB every time a bystander takes a step.
                battling = world.link_session_id is not None and world.link_type == 0x2211
                if battling:
                    last_remote_signature = None  # Refresh immediately on return.
                else:
                    signature = (watch_target,) + tuple(sorted(
                        (pid, p.get("mapGroup"), p.get("mapNum"), p.get("x"), p.get("y"), p.get("facing"), p.get("gender"), p.get("flags"),
                         p.get("tag"), p.get("name"), p.get("colour"), p.get("battleView"))
                        for pid, p in world.players.items()
                    ))
                    if signature != last_remote_signature or now - last_remote_publish >= 1.0:
                        slot_map = publish_remote_states(gdb, mailbox_address, world.players,
                                                         world.player_id, slot_map, roster_address, watch_target)
                        last_remote_signature = signature
                        last_remote_publish = now

                    if direct_mailbox_address is not None:
                        process_direct_mailbox(gdb, direct_mailbox_address, world)
                if world.link_session_id is not None and now - world.link_last_diag >= 2.0:
                    print(
                        "Cable Club traffic: "
                        f"sent={world.link_tx_frames} frames "
                        f"(pending {world.link_tx_pending}), "
                        f"received={world.link_rx_total_frames} server frames "
                        f"({world.link_rx_frames} non-empty, "
                        f"{world.link_rx_idle_frames} idle skipped; "
                        f"pending {world.link_rx_pending}), "
                        f"bridge_queue={len(world.link_frames)}."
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
                time.sleep(battle_interval if battling else poll_interval)
            except GDBError as error:
                print(f"mGBA bridge issue: {error}", file=sys.stderr)
                release_world_presence()
                gdb.close()
                gdb = None
            except (OSError, BridgeError, ValueError) as error:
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
    parser.add_argument("--tls", action="store_true", help="verify the world server using the system trust store")
    parser.add_argument("--tls-ca", help="verify the world server using this PEM certificate or CA")
    parser.add_argument("--join-code-file", type=Path, help="local text file containing the server join code")
    parser.add_argument("--trainer-name", required=True)
    parser.add_argument("--gender", type=int, choices=(0, 1), default=0)
    parser.add_argument("--identity-file", default=str(Path.home() / ".firered-netplay-identity.json"))
    parser.add_argument("--poll-interval", type=float,
                        help="override the default 20 ms field and 10 ms battle polling intervals (seconds)")
    args = parser.parse_args()
    if not args.map_file and (
        args.mailbox_address is None or args.link_mailbox_address is None
    ):
        parser.error("provide --map-file or both mailbox address overrides")
    if args.poll_interval is not None and not 0.01 <= args.poll_interval <= 1.0:
        parser.error("--poll-interval must be between 0.01 and 1.0 seconds")
    run(args)


if __name__ == "__main__":
    main()
