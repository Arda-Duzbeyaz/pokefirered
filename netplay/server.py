#!/usr/bin/env python3
"""Presence/state relay for the FireRed multiplayer prototype.

The desktop bridge reads and writes the ROM's EWRAM mailbox through mGBA's local
GDB server, then sends trainer presence and movement here for relay to the
other players. The server does not simulate the game or own individual saves.
It deliberately uses only the Python standard library so it is easy to run
locally.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import ssl
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROTOCOL_VERSION = 1
MAX_LINE_BYTES = 4096
MAX_PLAYERS_PER_WORLD = 20
BATTLE_VIEW_BYTES = 28
MAX_TRAINER_NAME_LENGTH = 7  # FireRed's PLAYER_NAME_LENGTH
CLIENT_HEARTBEAT_TIMEOUT_SECONDS = 30.0
LINK_TYPE_PLAYER_COUNTS = {
    0x1111: 2,  # LINKTYPE_TRADE
    0x1122: 2,  # LINKTYPE_TRADE_CONNECTING
    0x1133: 2,  # LINKTYPE_TRADE_SETUP
    0x1144: 2,  # LINKTYPE_TRADE_DISCONNECTED
    0x2211: 2,  # LINKTYPE_BATTLE
    0x2233: 2,  # LINKTYPE_SINGLE_BATTLE
    0x2244: 2,  # LINKTYPE_DOUBLE_BATTLE
    0x2255: 4,  # LINKTYPE_MULTI_BATTLE
}
LINK_COMMAND_WORDS = 8
LINK_FRAME_WINDOW = 64
LINK_PROGRESS_TIMEOUT = 8.0
LINK_CONTINUATION_TIMEOUT = 15.0
LINK_SAVE_TIMEOUT = 90.0
DIRECT_LINK_TYPES = {"battle": 0x2233, "trade": 0x1133}
WRITE_TIMEOUT = 5.0
SPECTATOR_BUFFER_LIMIT = 64 * 1024
WORLD_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


class ProtocolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class ClientSession:
    player_id: str
    world_id: str
    trainer_name: str
    gender: int
    writer: asyncio.StreamWriter
    colour: int = 0
    battle_view: str = ""
    last_seq: int = 0
    last_update_at: float = 0.0
    last_link_session_id: str | None = None
    last_link_type: int | None = None
    last_link_player_count: int = 0
    last_link_slot: int = 0
    state_flags: int = 0
    link_request_id: int | None = None
    link_queued_at: float = 0.0


@dataclass
class LinkSession:
    session_id: str
    world_id: str
    link_type: int
    player_ids: tuple[str, ...]
    slots: dict[str, int]
    last_sequences: dict[str, int]
    frame_buffers: dict[int, dict[str, list[int]]]
    last_progress_at: float
    next_frame_sequence: int = 1
    save_deadlines: dict[str, float] = field(default_factory=dict)
    saving_players: set[str] = field(default_factory=set)


@dataclass
class DirectInvitation:
    token: int
    activity: str
    sender: str
    target: str
    deadline: float
    accepted: bool = False

    @property
    def players(self) -> tuple[str, str]:
        return self.sender, self.target


class WorldServer:
    """Persistent player records with live, per-world presence."""

    def __init__(self, database: str | Path = "kanto-world.sqlite3",
                 heartbeat_timeout: float = CLIENT_HEARTBEAT_TIMEOUT_SECONDS,
                 join_code: str | None = None):
        if heartbeat_timeout <= 0:
            raise ValueError("heartbeat_timeout must be positive")
        self.database = str(database)
        self.heartbeat_timeout = heartbeat_timeout
        self.join_code = join_code
        self.db = sqlite3.connect(self.database)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self._create_schema()
        # Presence is process-local. A server restart marks old sockets offline;
        # saved identities and last-known positions remain available for resume.
        self.db.execute("UPDATE players SET online = 0")
        self.db.commit()
        self.sessions: dict[str, ClientSession] = {}
        # Cable Club link sessions are ephemeral and never persisted. Players
        # must both request the same native FireRed link type before packets
        # can be exchanged.
        self.link_waiting: dict[tuple[str, int, str | None], list[str]] = {}
        self.link_sessions: dict[str, LinkSession] = {}
        self.player_link_sessions: dict[str, str] = {}
        # Negotiated battle invitations only. The ROM link-battle transport is
        # a separate integration step; this broker never starts a battle by
        # itself or changes either player's save.
        self.battle_sessions: dict[str, dict[str, Any]] = {}
        self.direct_invitations: dict[int, DirectInvitation] = {}
        self.listener: asyncio.AbstractServer | None = None
        self.link_monitor: asyncio.Task | None = None
        self.client_tasks: set[asyncio.Task] = set()

    def _create_schema(self) -> None:
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS players (
                player_id TEXT PRIMARY KEY,
                world_id TEXT NOT NULL,
                resume_hash TEXT NOT NULL,
                trainer_name TEXT NOT NULL,
                gender INTEGER NOT NULL CHECK (gender IN (0, 1)),
                map_group INTEGER NOT NULL DEFAULT 0,
                map_num INTEGER NOT NULL DEFAULT 0,
                x INTEGER NOT NULL DEFAULT 0,
                y INTEGER NOT NULL DEFAULT 0,
                facing INTEGER NOT NULL DEFAULT 1,
                online INTEGER NOT NULL DEFAULT 0,
                last_seen INTEGER NOT NULL
            )"""
        )
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS players_world_online ON players(world_id, online)"
        )
        self.db.commit()

    async def start(self, host: str = "127.0.0.1", port: int = 8765,
                    tls: ssl.SSLContext | None = None) -> tuple[str, int]:
        self.listener = await asyncio.start_server(
            self._handle_client, host, port, limit=MAX_LINE_BYTES + 1, ssl=tls,
            **({"ssl_handshake_timeout": 5} if tls else {}),
        )
        self.link_monitor = asyncio.create_task(self._monitor_link_progress())
        socket = self.listener.sockets[0]
        address = socket.getsockname()
        return str(address[0]), int(address[1])

    async def close(self) -> None:
        if self.listener is not None:
            self.listener.close()
            await self.listener.wait_closed()
            self.listener = None
        if self.link_monitor is not None:
            self.link_monitor.cancel()
            await asyncio.gather(self.link_monitor, return_exceptions=True)
            self.link_monitor = None
        for session in self.sessions.values():
            session.writer.close()
        tasks = tuple(self.client_tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.db.close()

    async def _monitor_link_progress(self) -> None:
        while True:
            await asyncio.sleep(0.25)
            now = time.monotonic()
            for invitation in tuple(self.direct_invitations.values()):
                if now >= invitation.deadline:
                    await self._close_direct_invitation(invitation, "expired")
            for link in tuple(self.link_sessions.values()):
                if now - link.last_progress_at >= LINK_PROGRESS_TIMEOUT and not any(
                    now < link.save_deadlines[player_id] for player_id in link.saving_players
                ):
                    await self._end_link_session(link.session_id, "link_progress_timeout")
            for key in tuple(self.link_waiting):
                waiting = self.link_waiting.get(key)
                if key[2] is None or not waiting:
                    continue
                peers = [self.sessions[player_id] for player_id in waiting]
                if now - peers[0].link_queued_at < LINK_CONTINUATION_TIMEOUT:
                    continue
                del self.link_waiting[key]
                await asyncio.gather(
                    *(self._send(peer.writer, self._link_join_failure(peer, "link_continuation_timeout"))
                      for peer in peers),
                    return_exceptions=True,
                )

    @staticmethod
    def _integer(value: Any, minimum: int, maximum: int, field: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
            raise ProtocolError("invalid_field", f"{field} must be an integer from {minimum} to {maximum}")
        return value

    @staticmethod
    def _trainer_name(value: Any) -> str:
        if not isinstance(value, str):
            raise ProtocolError("invalid_trainer", "trainer.name must be text")
        name = " ".join(value.strip().split())
        if not name or len(name) > MAX_TRAINER_NAME_LENGTH:
            raise ProtocolError("invalid_trainer", f"trainer.name must be 1-{MAX_TRAINER_NAME_LENGTH} characters")
        if any(ord(char) < 32 or ord(char) == 127 for char in name):
            raise ProtocolError("invalid_trainer", "trainer.name contains control characters")
        return name

    @staticmethod
    def _token_hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @staticmethod
    def _decode_line(raw: bytes) -> dict[str, Any]:
        if not raw or len(raw) > MAX_LINE_BYTES:
            raise ProtocolError("message_too_large", "message must be a non-empty JSON line under 4096 bytes")
        try:
            message = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ProtocolError("invalid_json", "message must be valid UTF-8 JSON")
        if not isinstance(message, dict):
            raise ProtocolError("invalid_message", "message must be a JSON object")
        return message

    @staticmethod
    def _write(writer: asyncio.StreamWriter, message: dict[str, Any]) -> None:
        if writer.is_closing():
            return
        payload = json.dumps(message, separators=(",", ":"), ensure_ascii=True).encode("utf-8") + b"\n"
        writer.write(payload)


    @staticmethod
    async def _drain(writer: asyncio.StreamWriter) -> None:
        try:
            await asyncio.wait_for(writer.drain(), timeout=WRITE_TIMEOUT)
        except (asyncio.TimeoutError, ConnectionError):
            writer.close()
            raise

    async def _send(self, writer: asyncio.StreamWriter, message: dict[str, Any]) -> None:
        self._write(writer, message)
        await self._drain(writer)

    async def _broadcast(
        self,
        world_id: str,
        message: dict[str, Any],
        exclude_player_id: str | None = None,
    ) -> None:
        recipients = [
            session.writer
            for player_id, session in self.sessions.items()
            if session.world_id == world_id and player_id != exclude_player_id
        ]
        if recipients:
            # Enqueue all updates before yielding, so movement cannot arrive
            # after player_left and recreate a disconnected trainer.
            for writer in recipients:
                self._write(writer, message)
            await asyncio.gather(
                *(self._drain(writer) for writer in recipients),
                return_exceptions=True,
            )

    def _public_player(self, row: sqlite3.Row) -> dict[str, Any]:
        session = self.sessions.get(row["player_id"])
        return {
            "colour": session.colour if session else 0,
            "tag": unicodedata.normalize("NFKD", row["trainer_name"]).encode("ascii", "ignore").decode()[:7] or "TRAINER",
            "battleView": session.battle_view if session else "",
            "flags": session.state_flags if session else 0,
            "playerId": row["player_id"],
            "name": row["trainer_name"],
            "gender": row["gender"],
            "mapGroup": row["map_group"],
            "mapNum": row["map_num"],
            "x": row["x"],
            "y": row["y"],
            "facing": row["facing"],
            "online": bool(row["online"]),
        }

    def _snapshot(self, world_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM players WHERE world_id = ? AND online = 1 ORDER BY last_seen, player_id",
            (world_id,),
        ).fetchall()
        return [self._public_player(row) for row in rows]

    def _parse_position(self, state: dict[str, Any]) -> tuple[int, int, int, int, int, int]:
        return (
            self._integer(state.get("mapGroup"), 0, 255, "mapGroup"),
            self._integer(state.get("mapNum"), 0, 255, "mapNum"),
            self._integer(state.get("x"), 0, 255, "x"),
            self._integer(state.get("y"), 0, 255, "y"),
            self._integer(state.get("facing"), 1, 4, "facing"),
            self._integer(state.get("flags", 0), 0, 7, "flags") & 6,
        )

    def _update_position(self, session: ClientSession, position: tuple[int, int, int, int, int, int]) -> None:
        map_group, map_num, x, y, facing, flags = position
        self.db.execute(
            """UPDATE players SET map_group = ?, map_num = ?, x = ?, y = ?, facing = ?,
               last_seen = ? WHERE player_id = ?""",
            (map_group, map_num, x, y, facing, int(time.time()), session.player_id),
        )
        session.state_flags = flags

    def _join(self, hello: dict[str, Any], writer: asyncio.StreamWriter) -> tuple[ClientSession, str, str]:
        if hello.get("protocol") != PROTOCOL_VERSION:
            raise ProtocolError("protocol_mismatch", f"server requires protocol {PROTOCOL_VERSION}")
        world_id = hello.get("world", "kanto")
        if not isinstance(world_id, str) or not WORLD_RE.fullmatch(world_id):
            raise ProtocolError("invalid_world", "world must be 1-32 letters, digits, underscores or hyphens")

        if self.join_code is not None:
            supplied = hello.get("joinCode")
            if not isinstance(supplied, str) or not hmac.compare_digest(
                supplied.encode("utf-8"), self.join_code.encode("utf-8")
            ):
                raise ProtocolError("access_denied", "this world server requires its join code")

        initial_state = hello.get("initialState")
        if initial_state is not None and not isinstance(initial_state, dict):
            raise ProtocolError("invalid_field", "initialState must be an object")
        initial_position = self._parse_position(initial_state) if initial_state is not None else None

        player_id = hello.get("playerId")
        resume_token = hello.get("resumeToken")
        trainer = hello.get("trainer", {})
        if not isinstance(trainer, dict):
            raise ProtocolError("invalid_trainer", "trainer must be an object")

        now = int(time.time())
        if player_id is None and resume_token is None:
            name = self._trainer_name(trainer.get("name"))
            gender = self._integer(trainer.get("gender", 0), 0, 1, "trainer.gender")
            active_count = sum(1 for session in self.sessions.values() if session.world_id == world_id)
            if active_count >= MAX_PLAYERS_PER_WORLD:
                raise ProtocolError("world_full", f"this world already has {MAX_PLAYERS_PER_WORLD} active players")
            player_id = str(uuid.uuid4())
            resume_token = secrets.token_urlsafe(32)
            self.db.execute(
                """INSERT INTO players
                   (player_id, world_id, resume_hash, trainer_name, gender, online, last_seen)
                   VALUES (?, ?, ?, ?, ?, 1, ?)""",
                (player_id, world_id, self._token_hash(resume_token), name, gender, now),
            )
        elif isinstance(player_id, str) and isinstance(resume_token, str):
            # Report a duplicate login consistently, even when the world is full.
            if player_id in self.sessions:
                raise ProtocolError("already_online", "that trainer is already connected")
            row = self.db.execute(
                "SELECT * FROM players WHERE player_id = ? AND world_id = ?",
                (player_id, world_id),
            ).fetchone()
            if row is None or not hmac.compare_digest(row["resume_hash"], self._token_hash(resume_token)):
                raise ProtocolError("resume_denied", "player ID or resume token is not valid")
            name = self._trainer_name(trainer.get("name", row["trainer_name"]))
            gender = self._integer(trainer.get("gender", row["gender"]), 0, 1, "trainer.gender")
            active_count = sum(1 for session in self.sessions.values() if session.world_id == world_id)
            if active_count >= MAX_PLAYERS_PER_WORLD:
                raise ProtocolError("world_full", f"this world already has {MAX_PLAYERS_PER_WORLD} active players")
            self.db.execute(
                "UPDATE players SET trainer_name = ?, gender = ?, online = 1, last_seen = ? WHERE player_id = ?",
                (name, gender, now, player_id),
            )
        else:
            raise ProtocolError("invalid_resume", "send both playerId and resumeToken, or neither")

        # A colour belongs to one connected trainer, irrespective of the order
        # in which each client assigned its local sprite slots.
        used = {peer.colour for peer in self.sessions.values() if peer.world_id == world_id}
        colour = next(i for i in range(MAX_PLAYERS_PER_WORLD) if i not in used)
        session = ClientSession(player_id, world_id, name, gender, writer, colour=colour)
        if initial_position is not None:
            self._update_position(session, initial_position)
        self.db.commit()
        self.sessions[player_id] = session
        return session, resume_token, world_id

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        self.client_tasks.add(task)
        session: ClientSession | None = None
        try:
            raw = await asyncio.wait_for(reader.readline(), timeout=10)
            hello = self._decode_line(raw)
            if hello.get("type") != "hello":
                raise ProtocolError("hello_required", "first message must be hello")
            session, resume_token, world_id = self._join(hello, writer)
            await self._send(writer, {
                "type": "welcome",
                "protocol": PROTOCOL_VERSION,
                "playerId": session.player_id,
                "resumeToken": resume_token,
                "world": world_id,
                "maxPlayers": MAX_PLAYERS_PER_WORLD,
                "battleViewBytes": BATTLE_VIEW_BYTES,
                "players": self._snapshot(world_id),
            })
            await self._broadcast(
                world_id,
                {"type": "player_joined", "player": self._player_by_id(session.player_id)},
                exclude_player_id=session.player_id,
            )

            while True:
                raw = await asyncio.wait_for(reader.readline(), timeout=self.heartbeat_timeout)
                if not raw:
                    break
                message = self._decode_line(raw)
                if await self._handle_message(session, message) is False:
                    break
        except ProtocolError as error:
            try:
                await self._send(writer, {"type": "error", "code": error.code, "message": error.message})
            except (ConnectionError, asyncio.TimeoutError, asyncio.CancelledError):
                pass
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, ValueError):
            pass
        finally:
            try:
                if session is not None:
                    await self._leave(session)
            finally:
                writer.close()
                try:
                    await asyncio.wait_for(writer.wait_closed(), timeout=WRITE_TIMEOUT)
                except (ConnectionError, asyncio.TimeoutError):
                    pass
                finally:
                    self.client_tasks.discard(task)

    def _player_by_id(self, player_id: str) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM players WHERE player_id = ?", (player_id,)).fetchone()
        return self._public_player(row)

    def _publish_battle_view(self, session: ClientSession, data: str) -> None:
        if session.battle_view == data:
            return
        session.battle_view = data
        message = {"type": "player_state", "player": self._player_by_id(session.player_id)}
        # A slow spectator must never hold up the next cable command. Each
        # view is complete, so a lagging reader can catch up on the next
        # update or its periodic world snapshot. Bound outstanding writes.
        for peer in self.sessions.values():
            if peer is session or peer.world_id != session.world_id:
                continue
            if peer.writer.transport.get_write_buffer_size() < SPECTATOR_BUFFER_LIMIT:
                self._write(peer.writer, message)

    async def _end_link_session(self, session_id: str, reason: str) -> None:
        link = self.link_sessions.pop(session_id, None)
        if link is None:
            return
        for player_id in link.player_ids:
            self.player_link_sessions.pop(player_id, None)
            peer = self.sessions.get(player_id)
            if peer is not None:
                peer.last_link_session_id = session_id
                peer.last_link_type = link.link_type
                peer.last_link_player_count = len(link.player_ids)
                peer.last_link_slot = link.slots[player_id]
                if link.link_type == 0x2211:
                    self._publish_battle_view(peer, "")
        notification = {
            "type": "link_end",
            "sessionId": session_id,
            "reason": reason,
        }
        recipients = [
            self.sessions[player_id].writer
            for player_id in link.player_ids
            if player_id in self.sessions
        ]
        if recipients:
            await asyncio.gather(
                *(self._send(writer, notification) for writer in recipients),
                return_exceptions=True,
            )

    async def _leave_link(self, player_id: str, reason: str) -> None:
        for key, waiting in list(self.link_waiting.items()):
            if player_id in waiting:
                waiting.remove(player_id)
            if not waiting:
                self.link_waiting.pop(key, None)
        session_id = self.player_link_sessions.get(player_id)
        if session_id is not None:
            await self._end_link_session(session_id, reason)

    @staticmethod
    def _link_join_failure(session: ClientSession, reason: str) -> dict[str, Any]:
        return {
            "type": "link_join_failed",
            "requestId": session.link_request_id,
            "reason": reason,
        }

    def _direct_invitation_for(self, player_id: str) -> DirectInvitation | None:
        return next((invite for invite in self.direct_invitations.values()
                     if player_id in invite.players), None)

    def _direct_neighbors(self, a: str, b: str) -> bool:
        if a not in self.sessions or b not in self.sessions:
            return False
        first, second = self._player_by_id(a), self._player_by_id(b)
        return (
            self.sessions[a].world_id == self.sessions[b].world_id
            and (first["mapGroup"], first["mapNum"]) == (second["mapGroup"], second["mapNum"])
            and abs(first["x"] - second["x"]) + abs(first["y"] - second["y"]) == 1
        )

    async def _close_direct_invitation(self, invitation: DirectInvitation, reason: str) -> None:
        if self.direct_invitations.pop(invitation.token, None) is None:
            return
        peers = [self.sessions[id_] for id_ in invitation.players if id_ in self.sessions]
        for peer in peers:
            key = (peer.world_id, DIRECT_LINK_TYPES[invitation.activity], f"direct:{invitation.token}")
            if peer.player_id in self.link_waiting.get(key, []):
                del self.link_waiting[key]
                self._write(peer.writer, self._link_join_failure(peer, reason))
            self._write(peer.writer, {"type": "direct_closed", "token": invitation.token, "reason": reason})
        await asyncio.gather(*(self._drain(peer.writer) for peer in peers), return_exceptions=True)

    async def _handle_direct_invitation(self, session: ClientSession, message: dict[str, Any]) -> None:
        player_id = session.player_id
        kind = message["type"]
        if kind == "direct_invite":
            target = message.get("target")
            activity = message.get("activity")
            if (not isinstance(activity, str) or activity not in DIRECT_LINK_TYPES
                or not isinstance(target, str) or not self._direct_neighbors(player_id, target)
                or any(self._direct_invitation_for(id_) or id_ in self.player_link_sessions
                       or self.sessions[id_].state_flags & 4
                       or any(id_ in waiting for waiting in self.link_waiting.values())
                       for id_ in (player_id, target))):
                await self._send(session.writer, {"type": "direct_closed", "token": 0, "reason": "unavailable"})
                return
            token = uuid.uuid4().int & 0xFFFFFFFF
            while token == 0 or token in self.direct_invitations:
                token = uuid.uuid4().int & 0xFFFFFFFF
            invitation = DirectInvitation(token, activity, player_id, target, time.monotonic() + 20)
            self.direct_invitations[token] = invitation
            recipient = self.sessions[target]
            self._write(session.writer, {"type": "direct_sent", "token": token, "activity": activity})
            self._write(recipient.writer, {"type": "direct_offer", "token": token, "activity": activity,
                                          "peer": self._player_by_id(player_id)})
            await asyncio.gather(self._drain(session.writer), self._drain(recipient.writer),
                                 return_exceptions=True)
            return

        token = message.get("token")
        invitation = self._direct_invitation_for(player_id)
        if invitation is None or (
            invitation.token != token and not (kind == "direct_cancel" and token == 0 and player_id == invitation.sender)
        ):
            if kind == "direct_reply":
                await self._send(session.writer, {"type": "direct_closed", "token": 0, "reason": "unavailable"})
            return
        if kind == "direct_cancel":
            await self._close_direct_invitation(invitation, "cancelled")
        elif player_id == invitation.target and not invitation.accepted:
            if (message.get("accept") is not True or time.monotonic() >= invitation.deadline
                or not self._direct_neighbors(*invitation.players)):
                await self._close_direct_invitation(invitation, "declined_or_unavailable")
                return
            invitation.accepted = True
            invitation.deadline = time.monotonic() + LINK_CONTINUATION_TIMEOUT
            peers = [self.sessions[id_] for id_ in invitation.players]
            for peer in peers:
                self._write(peer.writer, {"type": "direct_ready", "token": invitation.token,
                                         "activity": invitation.activity})
            await asyncio.gather(*(self._drain(peer.writer) for peer in peers), return_exceptions=True)

    async def _handle_link_join(self, session: ClientSession, message: dict[str, Any]) -> None:
        link_type = self._integer(message.get("linkType"), 0, 0xFFFF, "linkType")
        required_players = LINK_TYPE_PLAYER_COUNTS.get(link_type)
        if required_players is None:
            raise ProtocolError("unsupported_link_type", f"FireRed link type 0x{link_type:04X} is not supported")
        if session.player_id in self.player_link_sessions:
            raise ProtocolError("already_in_link_session", "leave the current link session before joining another")
        if any(session.player_id in waiting for waiting in self.link_waiting.values()):
            raise ProtocolError("already_waiting", "leave the current matchmaking queue before joining another")

        request_id = message.get("requestId")
        session.link_request_id = (
            self._integer(request_id, 1, 2**31 - 1, "requestId") if request_id is not None else None
        )
        direct_token = message.get("directToken")
        direct = self._direct_invitation_for(session.player_id)
        continuation = None
        if direct_token is not None:
            if (direct is None or direct.token != direct_token or not direct.accepted
                or time.monotonic() >= direct.deadline or DIRECT_LINK_TYPES[direct.activity] != link_type
                or not self._direct_neighbors(*direct.players)):
                await self._send(session.writer, self._link_join_failure(session, "direct_partner_unavailable"))
                return
            continuation = f"direct:{direct.token}"
        elif direct is not None:
            await self._close_direct_invitation(direct, "entered_cable_club")

        if direct_token is None and link_type == 0x1144:
            if session.last_link_type not in (0x1111, 0x1122, 0x1133):
                await self._send(session.writer, self._link_join_failure(session, "link_session_required"))
                return
            continuation = session.last_link_session_id
        elif direct_token is None and link_type == 0x1122 and session.last_link_type in (0x1133, 0x1144):
            continuation = session.last_link_session_id
        elif direct_token is None and link_type == 0x2211 and session.last_link_type in (0x2233, 0x2244, 0x2255):
            continuation = session.last_link_session_id
            required_players = session.last_link_player_count

        key = (session.world_id, link_type, continuation)
        if direct_token is None and continuation is not None and sum(
            peer.last_link_session_id == continuation for peer in self.sessions.values()
        ) < required_players:
            await self._send(session.writer, self._link_join_failure(session, "link_partner_unavailable"))
            return
        waiting = self.link_waiting.setdefault(key, [])

        session.link_queued_at = time.monotonic()
        waiting.append(session.player_id)
        if len(waiting) < required_players:
            await self._send(session.writer, {
                "type": "link_waiting",
                "requestId": session.link_request_id,
                "linkType": link_type,
                "requiredPlayers": required_players,
                "waitingPlayers": len(waiting),
            })
            return

        player_ids = tuple(waiting[:required_players])
        del waiting[:required_players]
        if not waiting:
            self.link_waiting.pop(key, None)

        # A disconnected participant must never be included in a new session.
        if any(player_id not in self.sessions for player_id in player_ids):
            for player_id in player_ids:
                if player_id in self.sessions:
                    self.link_waiting.setdefault(key, []).append(player_id)
            return

        if direct_token is not None:
            player_ids = direct.players
            del self.direct_invitations[direct.token]
        elif continuation is not None:
            player_ids = tuple(sorted(player_ids, key=lambda player_id: self.sessions[player_id].last_link_slot))

        session_id = uuid.uuid4().hex
        slots = {player_id: slot for slot, player_id in enumerate(player_ids)}
        link = LinkSession(
            session_id=session_id,
            world_id=session.world_id,
            link_type=link_type,
            player_ids=player_ids,
            slots=slots,
            last_sequences={player_id: 0 for player_id in player_ids},
            frame_buffers={},
            last_progress_at=time.monotonic(),
        )
        self.link_sessions[session_id] = link
        for player_id in player_ids:
            self.player_link_sessions[player_id] = session_id

        players = [self._player_by_id(player_id) for player_id in player_ids]
        writers = []
        for player_id in player_ids:
            peer = self.sessions[player_id]
            writers.append(peer.writer)
            self._write(peer.writer, {
                "type": "link_ready",
                "requestId": peer.link_request_id,
                "sessionId": session_id,
                "linkType": link_type,
                "playerSlot": slots[player_id],
                "playerCount": required_players,
                "players": players,
            })
        await asyncio.gather(*(self._drain(writer) for writer in writers), return_exceptions=True)

    async def _handle_link_frame(self, session: ClientSession, message: dict[str, Any]) -> None:
        session_id = message.get("sessionId")
        if isinstance(session_id, str) and session_id == session.last_link_session_id:
            # A peer can close while cable packets for that session are in flight.
            return
        if not isinstance(session_id, str) or self.player_link_sessions.get(session.player_id) != session_id:
            raise ProtocolError("link_session_required", "join a matching Cable Club session before sending link data")
        link = self.link_sessions[session_id]

        sequence = self._integer(message.get("seq"), 1, 2**31 - 1, "seq")
        if sequence != link.last_sequences[session.player_id] + 1:
            await self._end_link_session(session_id, "link_sequence_mismatch")
            return
        if sequence >= link.next_frame_sequence + LINK_FRAME_WINDOW:
            await self._end_link_session(session_id, "link_frame_window_exceeded")
            return

        words = message.get("words")
        if not isinstance(words, list) or len(words) != LINK_COMMAND_WORDS:
            raise ProtocolError("invalid_link_frame", f"link frame must contain exactly {LINK_COMMAND_WORDS} words")
        checked_words = [
            self._integer(word, 0, 0xFFFF, f"words[{index}]")
            for index, word in enumerate(words)
        ]

        link.last_sequences[session.player_id] = sequence
        frame = link.frame_buffers.setdefault(sequence, {})
        frame[session.player_id] = checked_words
        self._write(session.writer, {
            "type": "link_frame_ack",
            "sessionId": session_id,
            "seq": sequence,
        })

        # Queue the complete frame on every socket before yielding. Concurrent
        # client handlers must not observe a removed frame and its old sequence.
        frame = link.frame_buffers.get(link.next_frame_sequence, {})
        recipients = [session.writer]
        if len(frame) == len(link.player_ids):
            outgoing = {
                "type": "link_frame",
                "sessionId": session_id,
                "seq": link.next_frame_sequence,
                "playerCount": len(link.player_ids),
                "commands": [frame[player_id] for player_id in link.player_ids],
            }
            del link.frame_buffers[link.next_frame_sequence]
            link.next_frame_sequence += 1
            link.last_progress_at = time.monotonic()
            recipients = [self.sessions[player_id].writer for player_id in link.player_ids]
            for writer in recipients:
                self._write(writer, outgoing)
        await asyncio.gather(*(self._drain(writer) for writer in recipients), return_exceptions=True)

    async def _expire_battle_invitations(self) -> None:
        now = time.time()
        for battle_id, battle in list(self.battle_sessions.items()):
            if battle["expiresAt"] > now:
                continue
            if self.battle_sessions.pop(battle_id, None) is None:
                continue
            recipients = [
                self.sessions[player_id].writer
                for player_id in (battle["challenger"], battle["target"])
                if player_id in self.sessions
            ]
            await asyncio.gather(
                *(self._send(writer, {"type": "battle_expired", "battleId": battle_id})
                  for writer in recipients),
                return_exceptions=True,
            )

    async def _handle_message(self, session: ClientSession, message: dict[str, Any]) -> bool:
        message_type = message.get("type")
        if message_type in ("direct_invite", "direct_reply", "direct_cancel"):
            await self._handle_direct_invitation(session, message)
            return True
        if message_type == "battle_view":
            # Only active battlers, last public moves, HP percentages and turn.
            # Never forward cable frames, pending commands or party data.
            data = message.get("data")
            if not isinstance(data, str) or (data and (
                not re.fullmatch(r"[a-f0-9]{56}", data) or data[:2] not in ("02", "04")
            )):
                raise ProtocolError("invalid_battle_view", "invalid spectator frame")
            if data:
                # Only the battle master runs the simulation. Attach the other
                # trainer's world colour to that single feed for both names.
                link = self.link_sessions.get(self.player_link_sessions.get(session.player_id))
                opponent = 0
                if link and link.link_type == 0x2211 and len(link.player_ids) == 2:
                    other = next(pid for pid in link.player_ids if pid != session.player_id)
                    opponent = self.sessions[other].colour + 1
                data = data[:6] + f"{opponent:02x}" + data[8:]
            self._publish_battle_view(session, data)
            return True
        if message_type == "heartbeat":
            await self._expire_battle_invitations()
            now = int(time.time())
            self.db.execute("UPDATE players SET last_seen = ? WHERE player_id = ?",
                            (now, session.player_id))
            self.db.commit()
            await self._send(session.writer, {"type": "pong", "time": now})
            return True
        if message_type == "snapshot":
            await self._send(session.writer, {"type": "snapshot", "players": self._snapshot(session.world_id)})
            return True
        if message_type == "link_join":
            await self._handle_link_join(session, message)
            return True
        if message_type == "link_frame":
            await self._handle_link_frame(session, message)
            return True
        if message_type == "link_saving":
            session_id = message.get("sessionId")
            saving = message.get("saving")
            if not isinstance(session_id, str) or not isinstance(saving, bool):
                raise ProtocolError("invalid_link_saving", "sessionId and boolean saving are required")
            if session_id == session.last_link_session_id:
                return True
            link = self.link_sessions.get(session_id)
            if link is None or link.link_type != 0x1144 or session.player_id not in link.slots:
                raise ProtocolError("invalid_link_saving", "the save window applies to an active trade animation")
            if saving and session.player_id not in link.save_deadlines:
                link.save_deadlines[session.player_id] = time.monotonic() + LINK_SAVE_TIMEOUT
                link.saving_players.add(session.player_id)
            elif not saving and session.player_id in link.saving_players:
                link.saving_players.remove(session.player_id)
                link.last_progress_at = time.monotonic()
            return True
        if message_type == "link_leave":
            await self._leave_link(session.player_id, "player_left_link")
            direct = self._direct_invitation_for(session.player_id)
            if direct is not None and direct.accepted:
                await self._close_direct_invitation(direct, "cancelled")
            await self._send(session.writer, {"type": "link_left"})
            return True
        if message_type == "leave":
            return False
        if message_type == "battle_challenge":
            await self._expire_battle_invitations()
            target_id = message.get("targetPlayerId")
            if not isinstance(target_id, str) or target_id == session.player_id:
                raise ProtocolError("invalid_target", "battle challenge needs another player's ID")
            target = self.sessions.get(target_id)
            if target is None or target.world_id != session.world_id:
                raise ProtocolError("player_unavailable", "that trainer is not online in this world")
            if any(player_id in self.player_link_sessions or any(player_id in waiting for waiting in self.link_waiting.values())
                   for player_id in (session.player_id, target_id)):
                raise ProtocolError("player_busy", "one of these trainers is already using Cable Club")
            if any(
                battle["status"] == "pending"
                and session.player_id in (battle["challenger"], battle["target"])
                for battle in self.battle_sessions.values()
            ) or any(
                battle["status"] == "pending"
                and target_id in (battle["challenger"], battle["target"])
                for battle in self.battle_sessions.values()
            ):
                raise ProtocolError("battle_pending", "one of these trainers already has a pending challenge")
            battle_id = str(uuid.uuid4())
            expires_at = int(time.time()) + 30
            self.battle_sessions[battle_id] = {
                "challenger": session.player_id,
                "target": target_id,
                "status": "pending",
                "expiresAt": expires_at,
            }
            await self._send(session.writer, {
                "type": "battle_challenge_sent",
                "battleId": battle_id,
                "targetPlayerId": target_id,
                "expiresAt": expires_at,
            })
            await self._send(target.writer, {
                "type": "battle_invite",
                "battleId": battle_id,
                "challenger": self._player_by_id(session.player_id),
                "expiresAt": expires_at,
            })
            return True
        if message_type == "battle_response":
            battle_id = message.get("battleId")
            accepted = message.get("accept")
            if not isinstance(battle_id, str) or not isinstance(accepted, bool):
                raise ProtocolError("invalid_battle_response", "battleId and boolean accept are required")
            battle = self.battle_sessions.get(battle_id)
            if battle is None or battle["status"] != "pending":
                raise ProtocolError("battle_unavailable", "that battle invitation is no longer pending")
            if battle["target"] != session.player_id:
                raise ProtocolError("not_battle_target", "only the invited trainer can respond")
            if time.time() >= battle["expiresAt"]:
                self.battle_sessions.pop(battle_id, None)
                challenger = self.sessions.get(battle["challenger"])
                if challenger is not None:
                    await self._send(challenger.writer, {"type": "battle_expired", "battleId": battle_id})
                raise ProtocolError("battle_expired", "that battle invitation has expired")
            challenger = self.sessions.get(battle["challenger"])
            if challenger is None:
                self.battle_sessions.pop(battle_id, None)
                raise ProtocolError("player_unavailable", "the challenging trainer disconnected")
            self.battle_sessions.pop(battle_id, None)
            if accepted:
                event = {
                    "type": "battle_negotiated",
                    "battleId": battle_id,
                    "challenger": battle["challenger"],
                    "target": battle["target"],
                    "transport": "not_yet_attached",
                }
                await self._send(challenger.writer, event)
                await self._send(session.writer, event)
            else:
                await self._send(challenger.writer, {"type": "battle_declined", "battleId": battle_id})
                await self._send(session.writer, {"type": "battle_response_ack", "battleId": battle_id, "accepted": False})
            return True
        if message_type == "battle_cancel":
            battle_id = message.get("battleId")
            battle = self.battle_sessions.get(battle_id) if isinstance(battle_id, str) else None
            if battle is None or battle["status"] != "pending" or battle["challenger"] != session.player_id:
                raise ProtocolError("battle_unavailable", "only the challenger can cancel a pending invitation")
            self.battle_sessions.pop(battle_id, None)
            target = self.sessions.get(battle["target"])
            if target is not None:
                await self._send(target.writer, {"type": "battle_cancelled", "battleId": battle_id})
            await self._send(session.writer, {"type": "battle_cancel_ack", "battleId": battle_id})
            return True
        if message_type != "move":
            raise ProtocolError(
                "unknown_message",
                "supported messages are heartbeat, snapshot, move, link_join, link_frame, link_leave, battle_challenge, battle_response, battle_cancel and leave",
            )

        sequence = self._integer(message.get("seq"), 1, 2**31 - 1, "seq")
        if sequence <= session.last_seq:
            raise ProtocolError("stale_sequence", "move sequence must increase for each player")
        now = time.monotonic()
        if session.last_update_at and now - session.last_update_at < 0.025:
            raise ProtocolError("rate_limited", "movement updates are limited to 40 per second")

        self._update_position(session, self._parse_position(message))
        self.db.commit()
        session.last_seq = sequence
        session.last_update_at = now
        state = self._player_by_id(session.player_id)
        direct = self._direct_invitation_for(session.player_id)
        if direct is not None and not self._direct_neighbors(*direct.players):
            await self._close_direct_invitation(direct, "moved_away")
        await self._send(session.writer, {"type": "state_ack", "seq": sequence})
        await self._broadcast(
            session.world_id,
            {"type": "player_state", "seq": sequence, "player": state},
            exclude_player_id=session.player_id,
        )
        return True

    async def _leave(self, session: ClientSession) -> None:
        if self.sessions.get(session.player_id) is not session:
            return
        self.sessions.pop(session.player_id, None)
        self.db.execute(
            "UPDATE players SET online = 0, last_seen = ? WHERE player_id = ?",
            (int(time.time()), session.player_id),
        )
        self.db.commit()
        await self._leave_link(session.player_id, "player_disconnected")
        direct = self._direct_invitation_for(session.player_id)
        if direct is not None:
            await self._close_direct_invitation(direct, "player_disconnected")
        # Cancel pending invitations involving a player who left.
        for battle_id, battle in list(self.battle_sessions.items()):
            if battle["status"] != "pending" or session.player_id not in (battle["challenger"], battle["target"]):
                continue
            self.battle_sessions.pop(battle_id, None)
            other_id = battle["target"] if battle["challenger"] == session.player_id else battle["challenger"]
            other = self.sessions.get(other_id)
            if other is not None:
                await asyncio.gather(self._send(other.writer, {"type": "battle_cancelled", "battleId": battle_id}), return_exceptions=True)
        await self._broadcast(
            session.world_id,
            {"type": "player_left", "playerId": session.player_id},
        )


async def _run_server(args: argparse.Namespace) -> None:
    tls = None
    if args.tls_cert is not None:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(args.tls_cert, args.tls_key)
    join_code = args.join_code_file.read_text(encoding="utf-8-sig").strip() if args.join_code_file else None
    if join_code == "":
        raise ValueError("join code file is empty")
    server = WorldServer(args.db, join_code=join_code)
    try:
        address = await server.start(args.host, args.port, tls=tls)
        print(f"FireRed world server listening on {address[0]}:{address[1]} "
              f"({'TLS' if tls else 'TCP'})")
        assert server.listener is not None
        await server.listener.serve_forever()
    finally:
        await server.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", default="kanto-world.sqlite3")
    parser.add_argument("--tls-cert", type=Path, help="PEM certificate chain for remote clients")
    parser.add_argument("--tls-key", type=Path, help="PEM private key for the server certificate")
    parser.add_argument("--join-code-file", type=Path, help="require the shared code in this local text file")
    args = parser.parse_args()
    if (args.tls_cert is None) != (args.tls_key is None):
        parser.error("provide both --tls-cert and --tls-key")
    try:
        asyncio.run(_run_server(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
