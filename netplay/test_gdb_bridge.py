import asyncio
import json
import socket
import ssl
import subprocess
import shutil
import struct
import tempfile
import threading
import unittest
from unittest.mock import Mock
from pathlib import Path

from gdb_bridge import (
    MAILBOX_HEADER, MAILBOX_MAGIC, MAILBOX_SIZE, MAILBOX_VERSION, REMOTE_PLAYER_COUNT,
    LINK_MAILBOX_HEADER, LINK_MAILBOX_MAGIC, LINK_MAILBOX_VERSION, LINK_MAILBOX_SIZE,
    LINK_QUEUE_CAPACITY, LINK_TX_OFFSET, LINK_RX_OFFSET, LINK_TX_PACKET, LINK_RX_PACKET,
    LINK_GAME_JOIN_REQUESTED, LINK_BRIDGE_CONNECTED, LINK_BRIDGE_WAITING,
    LINK_BRIDGE_SESSION_READY, LINK_BRIDGE_SESSION_FAILED, LINK_BRIDGE_HEARTBEAT,
    LOCAL_STATE_READY,
    MailboxBusy, MailboxNotReady,
    PLAYER_STATE, GDBRemote, assign_remote_slots, checksum, encode_packet,
    encode_player, local_snapshot_changed, parse_map_symbol, player_hash, publish_remote_states,
    process_link_mailbox, read_local_state, WorldConnection,
)
from server import WorldServer


def read_packet(conn, acknowledge=True):
    marker = conn.recv(1)
    if marker != b"$":
        raise AssertionError(f"expected packet start, got {marker!r}")
    payload = bytearray()
    while True:
        char = conn.recv(1)
        if char == b"#":
            break
        payload.extend(char)
    received = int(conn.recv(2), 16)
    if checksum(payload) != received:
        raise AssertionError("client sent an invalid packet checksum")
    if acknowledge:
        conn.sendall(b"+")
    return bytes(payload)




class BridgeWorldConnectionTests(unittest.IsolatedAsyncioTestCase):
    def test_a_stale_join_failure_cannot_abort_a_new_cable_request(self):
        client = WorldConnection("127.0.0.1", 8765, "kanto-test", "ASH", 0,
                                 Path(self.temp_dir.name) / "ash.json")
        client._send = Mock()
        client.request_link(0x1144)
        client._apply_message({"type": "link_join_failed", "requestId": 0})
        self.assertTrue(client.link_waiting)
        self.assertFalse(client.link_failed)

        client._apply_message({"type": "link_join_failed", "requestId": 1})
        self.assertFalse(client.link_waiting)
        self.assertTrue(client.link_failed)

    def test_trade_save_signal_is_sent_only_on_transition(self):
        client = WorldConnection("127.0.0.1", 8765, "kanto-test", "ASH", 0,
                                 Path(self.temp_dir.name) / "ash.json")
        client.link_session_id = "trade"
        client._send = Mock()

        for saving in (False, True, True, False, False):
            client.set_link_saving(saving)

        self.assertEqual([call.args[0] for call in client._send.call_args_list], [
            {"type": "link_saving", "sessionId": "trade", "saving": True},
            {"type": "link_saving", "sessionId": "trade", "saving": False},
        ])

    def test_connect_preserves_messages_coalesced_with_welcome(self):
        class FakeSocket:
            def __init__(self):
                self.chunks = [
                    (b'{"type":"welcome","playerId":"self","resumeToken":"token",'
                     b'"players":[]}\n{"type":"player_joined","player":'
                     b'{"playerId":"friend","name":"MISTY","online":true}}\n')
                ]
                self.sent = []

            def setsockopt(self, level, option, value):
                self.socket_option = (level, option, value)

            def settimeout(self, _timeout):
                pass

            def setblocking(self, _blocking):
                pass

            def sendall(self, payload):
                self.sent.append(payload)

            def recv(self, _size):
                if self.chunks:
                    return self.chunks.pop(0)
                raise BlockingIOError

            def close(self):
                pass

        fake_socket = FakeSocket()
        original_create_connection = socket.create_connection
        socket.create_connection = lambda *_args, **_kwargs: fake_socket
        try:
            with tempfile.TemporaryDirectory() as directory:
                client = WorldConnection("127.0.0.1", 8765, "kanto-test", "ASH", 0,
                                         Path(directory) / "identity.json")
                client.connect()
                self.assertEqual(fake_socket.socket_option, (socket.IPPROTO_TCP, socket.TCP_NODELAY, 1))
                self.assertEqual(client.players, {})
                client.poll()
                self.assertIn("friend", client.players)
                self.assertEqual(client.players["friend"]["name"], "MISTY")
        finally:
            socket.create_connection = original_create_connection

    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.server = WorldServer(Path(self.temp_dir.name) / "bridge-world.sqlite3")
        self.address = await self.server.start("127.0.0.1", 0)
        self.clients = []

    async def asyncTearDown(self):
        for client in self.clients:
            await asyncio.to_thread(client.close)
        await self.server.close()
        self.temp_dir.cleanup()

    async def test_bridge_replaces_stale_resume_identity_after_server_rejects_it(self):
        identity_path = Path(self.temp_dir.name) / "ash.json"
        first = WorldConnection(*self.address, "kanto-test", "ASH", 0, identity_path)
        await asyncio.to_thread(first.connect)
        original_player_id = first.player_id
        await asyncio.to_thread(first.close)
        await asyncio.sleep(0.05)

        stale_identity = json.loads(identity_path.read_text(encoding="utf-8"))
        stale_identity["resumeToken"] = "not-the-original-token"
        identity_path.write_text(json.dumps(stale_identity), encoding="utf-8")

        resumed = WorldConnection(*self.address, "kanto-test", "ASH", 0, identity_path)
        self.clients.append(resumed)
        await asyncio.to_thread(resumed.connect)
        self.assertNotEqual(resumed.player_id, original_player_id)
        saved_identity = json.loads(identity_path.read_text(encoding="utf-8"))
        self.assertEqual(saved_identity["playerId"], resumed.player_id)
        self.assertNotEqual(saved_identity["resumeToken"], "not-the-original-token")

    @unittest.skipUnless(shutil.which("openssl"), "TLS fixture requires OpenSSL")
    async def test_tls_connects_with_verified_server_certificate_and_join_code(self):
        directory = Path(self.temp_dir.name)
        cert, key = directory / "certificate.pem", directory / "key.pem"
        await asyncio.to_thread(
            subprocess.run, ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                             "-keyout", key, "-out", cert, "-days", "1", "-subj", "/CN=127.0.0.1",
                             "-addext", "subjectAltName=IP:127.0.0.1"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_tls.load_cert_chain(cert, key)
        await self.server.close()
        self.server = WorldServer(directory / "tls-world.sqlite3", join_code="friends-only")
        self.address = await self.server.start("127.0.0.1", 0, tls=server_tls)
        client_tls = ssl.create_default_context(cafile=str(cert))
        client = WorldConnection(*self.address, "kanto-test", "ASH", 0, directory / "tls.json",
                                 tls=client_tls, join_code="friends-only")
        self.clients.append(client)
        await asyncio.to_thread(client.connect)
        self.assertIn(client.player_id, self.server.sessions)
        await asyncio.to_thread(client.send_move, (1, 0, 2, 5, 5, 19, 11, 0, 0))
        await asyncio.sleep(.05)
        events = await asyncio.to_thread(client.poll)
        self.assertTrue(any(event["type"] == "state_ack" for event in events))

    async def test_bridge_clients_join_and_relay_a_remote_move(self):
        first = WorldConnection(*self.address, "kanto-test", "ASH", 0,
                                 Path(self.temp_dir.name) / "ash.json")
        second = WorldConnection(*self.address, "kanto-test", "MISTY", 1,
                                  Path(self.temp_dir.name) / "misty.json")
        self.clients.extend([first, second])
        await asyncio.to_thread(first.connect)
        await asyncio.to_thread(second.connect)
        await asyncio.sleep(0.05)
        await asyncio.to_thread(first.poll)
        self.assertEqual(len(first.players), 2)

        await asyncio.to_thread(second.send_move, (1, 1, 4, 0, 1, 12, 9, 0, 0))
        await asyncio.sleep(0.05)
        messages = await asyncio.to_thread(first.poll)
        state_messages = [message for message in messages if message.get("type") == "player_state"]
        self.assertEqual(len(state_messages), 1)
        self.assertEqual(state_messages[0]["player"]["name"], "MISTY")
        self.assertEqual((state_messages[0]["player"]["x"], state_messages[0]["player"]["y"]), (12, 9))

    async def test_initial_trainer_location_and_flags_are_visible_in_join_event(self):
        first = WorldConnection(*self.address, "kanto-test", "ASH", 0,
                                Path(self.temp_dir.name) / "ash.json")
        second = WorldConnection(*self.address, "kanto-test", "MISTY", 1,
                                 Path(self.temp_dir.name) / "misty.json")
        self.clients.extend([first, second])
        await asyncio.to_thread(first.connect)
        await asyncio.to_thread(second.connect, (1, 1, 4, 5, 6, 17, 10, 3, 0))
        await asyncio.sleep(0.05)
        messages = await asyncio.to_thread(first.poll)
        player = next(event["player"] for event in messages if event["type"] == "player_joined")
        self.assertEqual((player["mapGroup"], player["mapNum"], player["x"], player["y"]), (5, 6, 17, 10))
        self.assertEqual(player["flags"], 2)
        self.assertEqual(PLAYER_STATE.unpack(encode_player(player))[7], 2)

    async def test_four_players_each_receive_the_other_three_in_mailbox(self):
        trainers = [
            ("ASH", 0, (1, 0, 4, 0, 1, 10, 11, 0, 0)),
            ("MISTY", 1, (1, 1, 3, 0, 1, 12, 9, 0, 0)),
            ("BROCK", 0, (1, 0, 2, 0, 1, 14, 15, 0, 0)),
            ("TRACE", 1, (1, 1, 1, 0, 1, 18, 19, 0, 0)),
        ]
        clients_by_name = {}
        for name, gender, _state in trainers:
            client = WorldConnection(
                *self.address, "kanto-test", name, gender,
                Path(self.temp_dir.name) / f"{name.lower()}.json",
            )
            self.clients.append(client)
            await asyncio.to_thread(client.connect)
            clients_by_name[name] = client

        # Allow join notifications to reach the first two clients.
        await asyncio.sleep(0.05)
        for client in self.clients:
            await asyncio.to_thread(client.poll)

        for name, _gender, state in trainers:
            await asyncio.to_thread(clients_by_name[name].send_move, state)
            await asyncio.sleep(0.05)
            for client in self.clients:
                await asyncio.to_thread(client.poll)

        class FakeGDB:
            def __init__(self, base):
                self.base = base
                self.data = bytearray(MAILBOX_SIZE)
                MAILBOX_HEADER.pack_into(
                    self.data, 0, MAILBOX_MAGIC, MAILBOX_VERSION, MAILBOX_SIZE, 2, 0
                )

            def read_memory(self, address, size):
                start = address - self.base
                return bytes(self.data[start:start + size])

            def write_memory(self, address, data):
                start = address - self.base
                self.data[start:start + len(data)] = data

        base = 0x0201C000
        for name, _gender, _state in trainers:
            client = clients_by_name[name]
            fake_gdb = FakeGDB(base)
            slots = publish_remote_states(
                fake_gdb, base, client.players, client.player_id
            )
            self.assertEqual(len(slots), REMOTE_PLAYER_COUNT, name)
            actual = {}
            for slot, offset in enumerate((28, 40, 52)): 
                record = PLAYER_STATE.unpack_from(fake_gdb.data, offset)
                self.assertEqual(record[0], 1, name)
                actual[record[8]] = (record[5], record[6])
            # Use each remote client's own server snapshot for the authoritative
            # position values; the remote mailbox slots must match those records.
            expected = {
                player_hash(pid): (player["x"], player["y"])
                for pid, player in client.players.items() if pid != client.player_id
            }
            self.assertEqual(actual, expected, name)


class GDBBridgeTests(unittest.TestCase):
    def test_local_snapshot_change_detects_sequence_reset(self):
        previous = (1, 0, 4, 1, 2, 10, 11, 0, 0)
        reset_state = (1, 0, 2, 1, 2, 5, 6, 0, 0)
        self.assertTrue(local_snapshot_changed(2, 2, reset_state, previous))
        self.assertFalse(local_snapshot_changed(3, 2, reset_state, previous))
        self.assertFalse(local_snapshot_changed(2, 2, previous, previous))

    def test_packet_checksum_and_encoding(self):
        self.assertEqual(checksum(b"m02000000,34"), sum(b"m02000000,34") & 0xFF)
        packet = encode_packet(b"m02000000,34")
        self.assertTrue(packet.startswith(b"$m02000000,34#"))
        self.assertEqual(packet[-2:], f"{checksum(b'm02000000,34'):02x}".encode())

    def test_map_symbol_parser(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "firered.map"
            path.write_text(
                " 0x0201c120                gNetplayMailbox\n"
                " 0x0201c160                gNetplayLinkMailbox\n",
                encoding="utf-8",
            )
            self.assertEqual(parse_map_symbol(path), 0x0201C120)
            self.assertEqual(parse_map_symbol(path, "gNetplayLinkMailbox"), 0x0201C160)

    def test_map_symbol_must_be_in_ewram(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "firered.map"
            path.write_text(" 0x08001000                gNetplayMailbox\n", encoding="utf-8")
            with self.assertRaises(Exception):
                parse_map_symbol(path)

    def test_uninitialized_mailbox_is_retryable(self):
        class FakeGDB:
            def read_memory(self, address, size):
                return bytes(size)

        with self.assertRaises(MailboxNotReady):
            read_local_state(FakeGDB(), 0x02000000)

    def test_mailbox_and_player_record_sizes_are_stable(self):
        self.assertEqual(MAILBOX_HEADER.size, 16)
        self.assertEqual(PLAYER_STATE.size, 12)
        self.assertEqual(MAILBOX_SIZE, 64)
        self.assertEqual(LINK_MAILBOX_HEADER.size, 40)
        self.assertEqual(LINK_TX_PACKET.size, 16)
        self.assertEqual(LINK_RX_PACKET.size, 64)
        self.assertEqual(LINK_MAILBOX_SIZE, 1320)
        self.assertEqual(LINK_QUEUE_CAPACITY, 16)
        self.assertEqual(MAILBOX_HEADER.unpack(struct.pack("<IHHII", MAILBOX_MAGIC, MAILBOX_VERSION, MAILBOX_SIZE, 2, 4)),
                         (MAILBOX_MAGIC, MAILBOX_VERSION, MAILBOX_SIZE, 2, 4))

    def test_player_encoding_and_slot_assignment(self):
        player = {"playerId": "player-a", "gender": 1, "facing": 4,
                  "mapGroup": 2, "mapNum": 3, "x": 10, "y": 11}
        encoded = PLAYER_STATE.unpack(encode_player(player))
        self.assertEqual(encoded[:8], (1, 1, 4, 2, 3, 10, 11, 0))
        players = {"self": {}, "a": {}, "b": {}, "c": {}}
        slots = assign_remote_slots(players, "self")
        self.assertEqual(set(slots.values()), {0, 1, 2})
        self.assertEqual(assign_remote_slots(players, "self", slots), slots)


    def test_link_mailbox_requests_a_native_cable_club_session(self):
        class FakeGDB:
            def __init__(self, base):
                self.base = base
                self.data = bytearray(LINK_MAILBOX_SIZE)
                LINK_MAILBOX_HEADER.pack_into(
                    self.data, 0,
                    LINK_MAILBOX_MAGIC, LINK_MAILBOX_VERSION, LINK_MAILBOX_SIZE,
                    LINK_GAME_JOIN_REQUESTED, 0, 0x2233, 0xFF, 0,
                    0, 0, 0, 0, 1,
                )

            def read_memory(self, address, size):
                start = address - self.base
                return bytes(self.data[start:start + size])

            def write_memory(self, address, data):
                start = address - self.base
                self.data[start:start + len(data)] = data

        class FakeWorld:
            def __init__(self):
                self.sock = object()
                self.link_join_requested = False
                self.link_waiting = False
                self.link_session_id = None
                self.link_type = None
                self.link_slot = None
                self.link_player_count = 0
                self.link_frames = []
                self.link_ending = False
                self.link_last_frame = 0
                self.link_tx_cursor = 0
                self.link_rx_cursor = 0
                self.link_failed = False
                self.link_generation = None
                self.requested = []

            def request_link(self, link_type):
                self.requested.append(link_type)
                self.link_join_requested = True
                self.link_waiting = True
                self.link_type = link_type

        base = 0x02020000
        gdb = FakeGDB(base)
        world = FakeWorld()
        process_link_mailbox(gdb, base, world)

        self.assertEqual(world.requested, [0x2233])
        bridge_flags = struct.unpack_from("<I", gdb.data, 12)[0]
        self.assertEqual(
            bridge_flags & ~LINK_BRIDGE_HEARTBEAT,
            LINK_BRIDGE_CONNECTED | LINK_BRIDGE_WAITING,
        )
        self.assertEqual(gdb.data[18:20], b"\xFF\x00")
        first_heartbeat = bridge_flags & LINK_BRIDGE_HEARTBEAT
        process_link_mailbox(gdb, base, world)
        second_flags = struct.unpack_from("<I", gdb.data, 12)[0]
        self.assertNotEqual(first_heartbeat, second_flags & LINK_BRIDGE_HEARTBEAT)
        self.assertEqual(
            second_flags & ~LINK_BRIDGE_HEARTBEAT,
            LINK_BRIDGE_CONNECTED | LINK_BRIDGE_WAITING,
        )

    def test_new_rom_session_generation_replaces_old_server_session(self):
        class FakeGDB:
            def __init__(self, base):
                self.base = base
                self.data = bytearray(LINK_MAILBOX_SIZE)
                LINK_MAILBOX_HEADER.pack_into(
                    self.data, 0,
                    LINK_MAILBOX_MAGIC, LINK_MAILBOX_VERSION, LINK_MAILBOX_SIZE,
                    LINK_GAME_JOIN_REQUESTED,
                    LINK_BRIDGE_CONNECTED | LINK_BRIDGE_SESSION_READY,
                    0x2244, 0, 2, 0, 0, 0, 0, 2,
                )

            def read_memory(self, address, size):
                start = address - self.base
                return bytes(self.data[start:start + size])

            def write_memory(self, address, data):
                start = address - self.base
                self.data[start:start + len(data)] = data

        class FakeWorld:
            def __init__(self):
                self.sock = object()
                self.link_join_requested = True
                self.link_waiting = False
                self.link_session_id = "old-session"
                self.link_type = 0x2233
                self.link_slot = 0
                self.link_player_count = 2
                self.link_frames = []
                self.link_ending = False
                self.link_last_frame = 0
                self.link_tx_cursor = 0
                self.link_rx_cursor = 0
                self.link_failed = False
                self.link_generation = 1
                self.left = 0
                self.requested = []

            def leave_link(self):
                self.left += 1
                self.link_join_requested = False
                self.link_session_id = None
                self.link_slot = None
                self.link_player_count = 0
                self.link_frames.clear()

            def request_link(self, link_type):
                self.requested.append(link_type)
                self.link_join_requested = True
                self.link_waiting = True
                self.link_type = link_type

        base = 0x02020000
        gdb = FakeGDB(base)
        world = FakeWorld()
        process_link_mailbox(gdb, base, world)

        self.assertEqual(world.left, 1)
        self.assertEqual(world.link_generation, 2)
        self.assertEqual(world.requested, [0x2244])
        bridge_flags = struct.unpack_from("<I", gdb.data, 12)[0]
        self.assertEqual(
            bridge_flags & ~LINK_BRIDGE_HEARTBEAT,
            LINK_BRIDGE_CONNECTED | LINK_BRIDGE_WAITING,
        )

    def test_world_reconnect_marks_an_active_cable_club_session_failed(self):
        class FakeGDB:
            def __init__(self, base):
                self.base = base
                self.data = bytearray(LINK_MAILBOX_SIZE)
                LINK_MAILBOX_HEADER.pack_into(
                    self.data, 0,
                    LINK_MAILBOX_MAGIC, LINK_MAILBOX_VERSION, LINK_MAILBOX_SIZE,
                    LINK_GAME_JOIN_REQUESTED,
                    LINK_BRIDGE_CONNECTED | LINK_BRIDGE_SESSION_READY,
                    0x2233, 0, 2, 0, 0, 0, 0, 1,
                )

            def read_memory(self, address, size):
                start = address - self.base
                return bytes(self.data[start:start + size])

            def write_memory(self, address, data):
                start = address - self.base
                self.data[start:start + len(data)] = data

        class FakeWorld:
            def __init__(self):
                self.sock = object()
                self.link_join_requested = True
                self.link_waiting = False
                self.link_session_id = None
                self.link_type = 0x2233
                self.link_slot = None
                self.link_player_count = 0
                self.link_frames = []
                self.link_ending = False
                self.link_last_frame = 0
                self.link_tx_cursor = 0
                self.link_rx_cursor = 0
                self.link_failed = True
                self.link_generation = None

        base = 0x02020000
        gdb = FakeGDB(base)
        process_link_mailbox(gdb, base, FakeWorld())
        bridge_flags = struct.unpack_from("<I", gdb.data, 12)[0]
        self.assertEqual(
            bridge_flags & ~LINK_BRIDGE_HEARTBEAT,
            LINK_BRIDGE_CONNECTED | LINK_BRIDGE_SESSION_FAILED,
        )

    def test_link_mailbox_transfers_native_command_frames_both_directions(self):
        class FakeGDB:
            def __init__(self, base):
                self.base = base
                self.data = bytearray(LINK_MAILBOX_SIZE)
                LINK_MAILBOX_HEADER.pack_into(
                    self.data, 0,
                    LINK_MAILBOX_MAGIC, LINK_MAILBOX_VERSION, LINK_MAILBOX_SIZE,
                    LINK_GAME_JOIN_REQUESTED,
                    LINK_BRIDGE_CONNECTED | LINK_BRIDGE_SESSION_READY,
                    0x2233, 0, 2, 1, 0, 0, 0, 1,
                )

            def read_memory(self, address, size):
                start = address - self.base
                return bytes(self.data[start:start + size])

            def write_memory(self, address, data):
                start = address - self.base
                self.data[start:start + len(data)] = data

        class FakeWorld:
            def __init__(self):
                self.sock = object()
                self.link_join_requested = True
                self.link_waiting = False
                self.link_session_id = "cable-session"
                self.link_type = 0x2233
                self.link_slot = 0
                self.link_player_count = 2
                self.link_frames = [{
                    "type": "link_frame",
                    "sessionId": "cable-session",
                    "seq": 1,
                    "playerCount": 2,
                    "commands": [
                        [0x2222, 0x1133, 1, 2, 3, 4, 5, 6],
                        [0xCAFE, 7, 8, 9, 10, 11, 12, 13],
                    ],
                }]
                self.link_tx_frames = 0
                self.link_rx_frames = 0
                self.link_rx_total_frames = 0
                self.link_rx_idle_frames = 0
                self.link_tx_commands = {}
                self.link_rx_commands = [{} for _ in range(4)]
                self.link_ending = False
                self.link_last_frame = 0
                self.link_tx_cursor = 0
                self.link_rx_cursor = 0
                self.link_failed = False
                self.link_generation = None
                self.sent = []

            def send_link_frame(self, session_id, sequence, words):
                self.sent.append((session_id, sequence, words))

        base = 0x02020000
        gdb = FakeGDB(base)
        world = FakeWorld()
        outgoing = [0xAABB, 1, 2, 3, 4, 5, 6, 7]
        incoming_commands = [
            [0x2222, 0x1133, 1, 2, 3, 4, 5, 6],
            [0xCAFE, 7, 8, 9, 10, 11, 12, 13],
        ]
        world.link_frames[0]["commands"] = incoming_commands
        LINK_TX_PACKET.pack_into(gdb.data, LINK_TX_OFFSET, *outgoing)

        process_link_mailbox(gdb, base, world)

        self.assertEqual(world.sent, [("cable-session", 1, outgoing)])
        self.assertEqual(struct.unpack_from("<I", gdb.data, 24)[0], 1)
        self.assertEqual(struct.unpack_from("<I", gdb.data, 28)[0], 1)
        received = LINK_RX_PACKET.unpack_from(gdb.data, LINK_RX_OFFSET)
        self.assertEqual(
            received,
            tuple(incoming_commands[0] + incoming_commands[1] + [0] * 16),
        )
        self.assertEqual(world.link_frames, [])
        self.assertEqual(world.link_tx_commands, {0xAABB: 1})
        self.assertEqual(world.link_rx_total_frames, 1)
        self.assertEqual(world.link_rx_idle_frames, 0)
        self.assertEqual(world.link_rx_commands[0], {0x2222: 1})
        self.assertEqual(world.link_rx_commands[1], {0xCAFE: 1})

    def test_link_mailbox_counts_idle_server_frames_without_injecting_them(self):
        class FakeGDB:
            def __init__(self, base):
                self.base = base
                self.data = bytearray(LINK_MAILBOX_SIZE)
                LINK_MAILBOX_HEADER.pack_into(
                    self.data, 0,
                    LINK_MAILBOX_MAGIC, LINK_MAILBOX_VERSION, LINK_MAILBOX_SIZE,
                    LINK_GAME_JOIN_REQUESTED,
                    LINK_BRIDGE_CONNECTED | LINK_BRIDGE_SESSION_READY,
                    0x2233, 0, 2, 0, 0, 0, 0, 1,
                )

            def read_memory(self, address, size):
                start = address - self.base
                return bytes(self.data[start:start + size])

            def write_memory(self, address, data):
                start = address - self.base
                self.data[start:start + len(data)] = data

        class FakeWorld:
            def __init__(self):
                self.sock = object()
                self.link_join_requested = True
                self.link_waiting = False
                self.link_session_id = "cable-session"
                self.link_type = 0x2233
                self.link_slot = 0
                self.link_player_count = 2
                self.link_frames = [{
                    "type": "link_frame", "sessionId": "cable-session",
                    "seq": 1, "playerCount": 2,
                    "commands": [[0] * 8, [0] * 8],
                }]
                self.link_tx_frames = 0
                self.link_rx_frames = 0
                self.link_rx_total_frames = 0
                self.link_rx_idle_frames = 0
                self.link_tx_commands = {}
                self.link_rx_commands = [{} for _ in range(4)]
                self.link_ending = False
                self.link_last_frame = 0
                self.link_tx_cursor = 0
                self.link_rx_cursor = 0
                self.link_failed = False
                self.link_generation = None

        base = 0x02020000
        gdb = FakeGDB(base)
        world = FakeWorld()
        process_link_mailbox(gdb, base, world)

        self.assertEqual(world.link_rx_total_frames, 1)
        self.assertEqual(world.link_rx_frames, 0)
        self.assertEqual(world.link_rx_idle_frames, 1)
        self.assertEqual(struct.unpack_from("<I", gdb.data, 28)[0], 0)
        self.assertEqual(world.link_frames, [])

    def test_active_link_ends_when_a_save_state_restores_old_ring_cursors(self):
        base = 0x02010000
        memory = bytearray(LINK_MAILBOX_SIZE)
        LINK_MAILBOX_HEADER.pack_into(
            memory, 0, LINK_MAILBOX_MAGIC, LINK_MAILBOX_VERSION, LINK_MAILBOX_SIZE,
            LINK_GAME_JOIN_REQUESTED, LINK_BRIDGE_SESSION_READY, 0x2233,
            0, 2, 3, 2, 1, 1, 7,
        )
        gdb = Mock()
        gdb.read_memory.side_effect = lambda address, size: bytes(memory[address - base:address - base + size])

        def write_memory(address, data):
            memory[address - base:address - base + len(data)] = data

        gdb.write_memory.side_effect = write_memory
        world = WorldConnection("localhost", 8765, "kanto", "ASH", 0, Path("identity.json"))
        world.sock = Mock()
        world.link_generation = 7
        world.link_join_requested = True
        world.link_session_id = "active-link"
        world.link_slot = 0
        world.link_player_count = 2
        world.link_tx_cursor = 12
        world.link_rx_cursor = 5

        process_link_mailbox(gdb, base, world)

        self.assertTrue(world.link_failed)
        self.assertIsNone(world.link_session_id)
        self.assertTrue(struct.unpack_from("<I", memory, 12)[0] & LINK_BRIDGE_SESSION_FAILED)
        world.sock.sendall.assert_called_once_with(b'{"type":"link_leave"}\n')

    def test_direct_link_reads_the_token_after_observing_the_new_link_request(self):
        base = 0x02010000
        direct = base + LINK_MAILBOX_SIZE
        header = LINK_MAILBOX_HEADER.pack(
            LINK_MAILBOX_MAGIC, LINK_MAILBOX_VERSION, LINK_MAILBOX_SIZE,
            LINK_GAME_JOIN_REQUESTED, LINK_BRIDGE_CONNECTED, 0x2233,
            0xFF, 0, 0, 0, 0, 0, 1,
        )
        gdb = Mock()
        gdb.read_memory.side_effect = [header, struct.pack("<I", 1234)]
        world = WorldConnection("localhost", 8765, "kanto", "ASH", 0, Path("identity.json"))
        world.sock = Mock()

        process_link_mailbox(gdb, base, world, direct)

        self.assertEqual([call.args for call in gdb.read_memory.call_args_list],
                         [(base, LINK_MAILBOX_HEADER.size), (direct + 16, 4)])
        sent = json.loads(world.sock.sendall.call_args.args[0])
        self.assertEqual(sent["directToken"], 1234)

    def test_gdb_remote_memory_write_round_trip(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        host, port = listener.getsockname()

        def fake_stub():
            conn, _ = listener.accept()
            try:
                request = read_packet(conn)
                self.assertEqual(request, b"M2000000,4:01020304")
                conn.sendall(b"+" + encode_packet(b"OK"))
                self.assertEqual(conn.recv(1), b"+")
            finally:
                conn.close()
                listener.close()

        thread = threading.Thread(target=fake_stub, daemon=True)
        thread.start()
        client = GDBRemote(host, port)
        try:
            client.write_memory(0x02000000, b"\x01\x02\x03\x04")
        finally:
            client.close()
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())

    def test_mailbox_read_and_remote_publish_use_seqlock(self):
        class FakeGDB:
            def __init__(self, base, data):
                self.base = base
                self.data = bytearray(data)

            def read_memory(self, address, size):
                start = address - self.base
                return bytes(self.data[start:start + size])

            def write_memory(self, address, data):
                start = address - self.base
                self.data[start:start + len(data)] = data

        base = 0x0201C120
        mailbox = bytearray(MAILBOX_SIZE)
        MAILBOX_HEADER.pack_into(mailbox, 0, MAILBOX_MAGIC, MAILBOX_VERSION,
                                 MAILBOX_SIZE, 2, 0)
        PLAYER_STATE.pack_into(mailbox, 16, 1, 0, 4, 1, 2, 10, 11, 0, 0)
        gdb = FakeGDB(base, mailbox)

        sequence, local = read_local_state(gdb, base)
        self.assertEqual(sequence, 2)
        self.assertEqual(local[0], 0)  # An old active record without READY is ignored.

        PLAYER_STATE.pack_into(gdb.data, 16, 1, 0, 4, 1, 2, 10, 11, LOCAL_STATE_READY, 0)
        sequence, local = read_local_state(gdb, base)
        self.assertEqual(sequence, 2)
        self.assertEqual(local[:7], (1, 0, 4, 1, 2, 10, 11))
        self.assertEqual(local[7], LOCAL_STATE_READY)

        struct.pack_into("<I", gdb.data, 8, 3)
        with self.assertRaises(MailboxBusy):
            read_local_state(gdb, base)
        struct.pack_into("<I", gdb.data, 8, 4)

        players = {
            "local": {"playerId": "local"},
            "remote-a": {"playerId": "remote-a", "gender": 1, "facing": 3,
                          "mapGroup": 2, "mapNum": 4, "x": 20, "y": 21},
            "remote-b": {"playerId": "remote-b", "gender": 0, "facing": 1,
                          "mapGroup": 2, "mapNum": 4, "x": 22, "y": 23},
            "remote-c": {"playerId": "remote-c", "gender": 1, "facing": 2,
                          "mapGroup": 2, "mapNum": 4, "x": 24, "y": 25},
        }
        slots = publish_remote_states(gdb, base, players, "local")
        self.assertEqual(set(slots.values()), {0, 1, 2})
        _, _, _, _, remote_sequence = MAILBOX_HEADER.unpack_from(gdb.data)
        self.assertEqual(remote_sequence, 2)
        remote0 = PLAYER_STATE.unpack_from(gdb.data, 28)
        remote1 = PLAYER_STATE.unpack_from(gdb.data, 40)
        remote2 = PLAYER_STATE.unpack_from(gdb.data, 52)
        self.assertEqual(remote0[0], 1)
        self.assertEqual(remote1[0], 1)
        self.assertEqual(remote2[0], 1)

        publish_remote_states(gdb, base, {"local": {"playerId": "local"}}, "local", slots)
        _, _, _, _, remote_sequence = MAILBOX_HEADER.unpack_from(gdb.data)
        self.assertEqual(remote_sequence, 4)
        self.assertEqual(PLAYER_STATE.unpack_from(gdb.data, 28)[0], 0)
        self.assertEqual(PLAYER_STATE.unpack_from(gdb.data, 40)[0], 0)
        self.assertEqual(PLAYER_STATE.unpack_from(gdb.data, 52)[0], 0)

        roster = base + len(gdb.data)
        gdb.data.extend(struct.pack("<IHH", 0x54534F52, 1, 420) + bytes(380) + b"!" * 32)
        view = b"\x02" + bytes(27)
        peers = {f"p{i:02}": {"playerId": f"p{i:02}", "x": i, "name": f"N{i}", "colour": i}
                 for i in range(19)}
        peers["p18"]["battleView"] = view.hex()
        target = player_hash("p18")
        slots = publish_remote_states(gdb, base, peers, "local", {}, roster, target)
        self.assertEqual(len(slots), 19)
        self.assertEqual(gdb.data[roster - base + 8], 20)
        self.assertEqual(gdb.data[roster - base + 192 + 5], 18)
        self.assertEqual(gdb.data[-72:-64], struct.pack("<7sB", b"N18", 18 | 128))
        self.assertEqual(gdb.data[-64:-32], struct.pack("<I", target) + view)
        self.assertEqual(gdb.data[-32:], b"!" * 32)

    def test_gdb_remote_supports_no_ack_mode_without_sending_ack(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        host, port = listener.getsockname()

        received = []

        def fake_stub():
            conn, _ = listener.accept()
            try:
                request = read_packet(conn, acknowledge=False)
                self.assertEqual(request, b"qAttached")
                conn.sendall(encode_packet(b"1"))
                conn.settimeout(0.1)
                try:
                    received.append(conn.recv(1))
                except socket.timeout:
                    received.append(b"")
            finally:
                conn.close()
                listener.close()

        thread = threading.Thread(target=fake_stub, daemon=True)
        thread.start()
        client = GDBRemote(host, port)
        self.assertEqual(client.command("qAttached"), "1")
        thread.join(timeout=2)
        client.close()
        self.assertFalse(thread.is_alive())
        self.assertEqual(received, [b""])

    def test_gdb_remote_resume_sends_continue_before_memory_reads(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        host, port = listener.getsockname()

        def fake_stub():
            conn, _ = listener.accept()
            try:
                request = read_packet(conn, acknowledge=False)
                self.assertEqual(request, b"c")
                conn.sendall(b"+")
                request = read_packet(conn)
                self.assertEqual(request, b"m2000000,4")
                conn.sendall(b"+" + encode_packet(b"01020304"))
                self.assertEqual(conn.recv(1), b"+")
            finally:
                conn.close()
                listener.close()

        thread = threading.Thread(target=fake_stub, daemon=True)
        thread.start()
        client = GDBRemote(host, port)
        try:
            client.resume()
            self.assertEqual(client.read_memory(0x02000000, 4), b"\x01\x02\x03\x04")
        finally:
            client.close()
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())

    def test_gdb_remote_memory_read_round_trip(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        host, port = listener.getsockname()
        expected = bytes(range(16))

        def fake_stub():
            conn, _ = listener.accept()
            try:
                request = read_packet(conn)
                self.assertEqual(request, b"m2000000,10")
                response = expected.hex().encode()
                conn.sendall(b"+" + encode_packet(response))
                self.assertEqual(conn.recv(1), b"+")
            finally:
                conn.close()
                listener.close()

        thread = threading.Thread(target=fake_stub, daemon=True)
        thread.start()
        client = GDBRemote(host, port)
        try:
            self.assertEqual(client.read_memory(0x02000000, 16), expected)
        finally:
            client.close()
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())


if __name__ == "__main__":
    unittest.main(verbosity=2)
