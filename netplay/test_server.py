import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from server import SPECTATOR_BUFFER_LIMIT, WorldServer


async def read_message(reader):
    line = await asyncio.wait_for(reader.readline(), timeout=2)
    if not line:
        raise AssertionError("connection closed before a response arrived")
    return json.loads(line.decode("utf-8"))


class WorldServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self.temp_dir.name) / "test-world.sqlite3"
        self.server = WorldServer(db_path)
        self.address = await self.server.start("127.0.0.1", 0)
        self.clients = []

    async def asyncTearDown(self):
        for reader, writer in self.clients:
            writer.close()
        if self.clients:
            await asyncio.gather(*(writer.wait_closed() for _, writer in self.clients), return_exceptions=True)
        await self.server.close()
        self.temp_dir.cleanup()

    async def connect(self, name, player_id=None, resume_token=None, position=None):
        reader, writer = await asyncio.open_connection(*self.address)
        self.clients.append((reader, writer))
        hello = {
            "type": "hello",
            "protocol": 1,
            "world": "kanto-test",
            "trainer": {"name": name, "gender": 0},
        }
        if player_id is not None:
            hello["playerId"] = player_id
            hello["resumeToken"] = resume_token
        if position is not None:
            hello["initialState"] = dict(zip(("mapGroup", "mapNum", "x", "y"), position), facing=1)
        writer.write(json.dumps(hello).encode("utf-8") + b"\n")
        await writer.drain()
        return reader, writer, await read_message(reader)

    async def test_twenty_players_have_distinct_colours_and_reject_an_extra_player(self):
        peers = [await self.connect(f"USER{i}") for i in range(20)]
        welcome = peers[-1][2]
        self.assertEqual(welcome["maxPlayers"], 20)
        self.assertEqual({p["colour"] for p in welcome["players"]}, set(range(20)))
        self.assertEqual((await self.connect("EXTRA"))[2]["code"], "world_full")
        peers[0][1].close()
        await peers[0][1].wait_closed()
        while (await read_message(peers[-1][0]))["type"] != "player_left":
            pass
        replacement = (await self.connect("NEW"))[2]
        self.assertEqual({p["colour"] for p in replacement["players"]}, set(range(20)))

    async def test_duplicate_resume_is_reported_as_already_online_when_world_is_full(self):
        first = await self.connect("ASH")
        for i in range(19):
            await self.connect(f"P{i}")

        duplicate = await self.connect("ASH", first[2]["playerId"], first[2]["resumeToken"])
        self.assertEqual(duplicate[2]["type"], "error")
        self.assertEqual(duplicate[2]["code"], "already_online")

    async def test_heartbeats_keep_an_idle_player_connected(self):
        self.server.heartbeat_timeout = 0.1
        first = await self.connect("ASH")
        player_id = first[2]["playerId"]

        for _ in range(3):
            first[1].write(b'{"type":"heartbeat"}\n')
            await first[1].drain()
            pong = await read_message(first[0])
            self.assertEqual(pong["type"], "pong")
            await asyncio.sleep(0.06)

        self.assertIn(player_id, self.server.sessions)

    async def test_heartbeat_timeout_releases_a_stale_world_slot(self):
        self.server.heartbeat_timeout = 0.1
        first = await self.connect("ASH")
        player_id = first[2]["playerId"]

        for _ in range(50):
            if player_id not in self.server.sessions:
                break
            await asyncio.sleep(0.01)
        self.assertNotIn(player_id, self.server.sessions)

        second = await self.connect("MISTY")
        self.assertEqual(second[2]["type"], "welcome")

    async def test_movement_is_broadcast_and_acknowledged(self):
        first = await self.connect("ASH")
        second = await self.connect("MISTY")
        await read_message(first[0])

        first[1].write(json.dumps({
            "type": "move", "seq": 1,
            "mapGroup": 0, "mapNum": 1, "x": 12, "y": 9, "facing": 4,
        }).encode("utf-8") + b"\n")
        await first[1].drain()

        ack = await read_message(first[0])
        update = await read_message(second[0])
        self.assertEqual(ack, {"type": "state_ack", "seq": 1})
        self.assertEqual(update["type"], "player_state")
        self.assertEqual(update["player"]["name"], "ASH")
        self.assertEqual(update["player"]["x"], 12)
        self.assertEqual(update["player"]["y"], 9)
        self.assertEqual(update["player"]["mapNum"], 1)

    async def test_player_can_reconnect_and_keep_saved_position(self):
        first = await self.connect("ASH")
        player_id = first[2]["playerId"]
        token = first[2]["resumeToken"]
        first[1].write(json.dumps({
            "type": "move", "seq": 1,
            "mapGroup": 0, "mapNum": 2, "x": 4, "y": 7, "facing": 1,
        }).encode("utf-8") + b"\n")
        await first[1].drain()
        await read_message(first[0])
        first[1].close()
        await first[1].wait_closed()
        for _ in range(50):
            if player_id not in self.server.sessions:
                break
            await asyncio.sleep(0.01)

        resumed = await self.connect("ASH", player_id, token)
        self.assertEqual(resumed[2]["type"], "welcome")
        self.assertEqual(resumed[2]["playerId"], player_id)
        saved = next(player for player in resumed[2]["players"] if player["playerId"] == player_id)
        self.assertEqual((saved["mapNum"], saved["x"], saved["y"]), (2, 4, 7))

    async def test_player_can_resume_after_server_restart(self):
        first = await self.connect("ASH")
        player_id = first[2]["playerId"]
        token = first[2]["resumeToken"]
        first[1].write(json.dumps({
            "type": "move", "seq": 1,
            "mapGroup": 0, "mapNum": 3, "x": 21, "y": 5, "facing": 2,
        }).encode("utf-8") + b"\n")
        await first[1].drain()
        await read_message(first[0])
        first[1].close()
        await first[1].wait_closed()
        for _ in range(50):
            if player_id not in self.server.sessions:
                break
            await asyncio.sleep(0.01)

        await self.server.close()
        self.server = WorldServer(Path(self.temp_dir.name) / "test-world.sqlite3")
        self.address = await self.server.start("127.0.0.1", 0)
        resumed = await self.connect("ASH", player_id, token)
        self.assertEqual(resumed[2]["type"], "welcome")
        saved = next(player for player in resumed[2]["players"] if player["playerId"] == player_id)
        self.assertEqual((saved["mapNum"], saved["x"], saved["y"]), (3, 21, 5))

    async def _join_link_session(self, first, second, link_type=0x2233):
        first[1].write(json.dumps({
            "type": "link_join", "linkType": link_type,
        }).encode("utf-8") + b"\n")
        await first[1].drain()
        waiting = await read_message(first[0])
        self.assertEqual(waiting["type"], "link_waiting")

        second[1].write(json.dumps({
            "type": "link_join", "linkType": link_type,
        }).encode("utf-8") + b"\n")
        await second[1].drain()
        first_ready = await read_message(first[0])
        second_ready = await read_message(second[0])
        self.assertEqual(first_ready["type"], "link_ready")
        self.assertEqual(second_ready["type"], "link_ready")
        return first_ready, second_ready

    async def direct_message(self, client, **message):
        client[1].write(json.dumps(message).encode() + b'\n')
        await client[1].drain()

    async def test_spectators_receive_one_live_feed_outside_the_cable_link(self):
        first = await self.connect("RED")
        second = await self.connect("BLUE")
        await read_message(first[0])
        spectator = await self.connect("ORÇUN")
        self.assertEqual(next(p["tag"] for p in spectator[2]["players"] if p["name"] == "ORÇUN"), "ORCUN")
        for player in first, second:
            await read_message(player[0])
        await self._join_link_session(first, second, 0x2211)
        frame = "020300ff" + "19005500234a" + "8f0022002364" + "00" * 12
        await self.direct_message(first, type="battle_view", data=frame)
        message = await read_message(spectator[0])
        self.assertEqual(message["type"], "player_state")
        self.assertEqual(message["player"]["battleView"], frame[:6] + "02" + frame[8:])
        self.assertNotIn(spectator[2]["playerId"], self.server.player_link_sessions)
        await self.direct_message(first, type="battle_view", data="")
        self.assertEqual((await read_message(spectator[0]))["player"]["battleView"], "")

    async def test_bad_battle_frame_is_rejected(self):
        client = await self.connect("BAD")
        await self.direct_message(client, type="battle_view", data="ff" * 28)
        self.assertEqual((await read_message(client[0]))["code"], "invalid_battle_view")

    async def test_slow_viewer_cannot_delay_a_move_or_keep_an_ended_feed(self):
        first = await self.connect("RED")
        second = await self.connect("BLUE")
        await read_message(first[0])
        spectator = await self.connect("WATCH")
        for player in first, second:
            await read_message(player[0])
        ready, _ = await self._join_link_session(first, second, 0x2211)
        viewer = self.server.sessions[spectator[2]["playerId"]].writer
        frame = "02010000" + "00" * 24
        with patch.object(viewer.transport, "get_write_buffer_size", return_value=SPECTATOR_BUFFER_LIMIT):
            await self.direct_message(first, type="battle_view", data=frame)
            self.assertEqual((await read_message(second[0]))["type"], "player_state")
            for player in first, second:
                await self.direct_message(player, type="link_frame", sessionId=ready["sessionId"],
                                          seq=1, words=[0xBBBB, 12] + [0] * 6)
                self.assertEqual((await read_message(player[0]))["type"], "link_frame_ack")
            for player in first, second:
                self.assertEqual((await read_message(player[0]))["type"], "link_frame")

        # The viewer missed turn one and can recover directly on turn two.
        await self.direct_message(first, type="battle_view", data="0202" + frame[4:])
        view = (await read_message(spectator[0]))["player"]["battleView"]
        self.assertEqual(view[:4], "0202")
        await self.direct_message(second, type="link_leave")
        self.assertEqual((await read_message(spectator[0]))["player"]["battleView"], "")
        await self.direct_message(spectator, type="snapshot")
        snapshot = await read_message(spectator[0])
        self.assertTrue(all(not player["battleView"] for player in snapshot["players"]))

    async def test_overworld_invite_pairs_only_the_two_consented_trainers(self):
        first = await self.connect("RED", position=(1, 37, 11, 15))
        second = await self.connect("BLUE", position=(1, 37, 12, 15))
        await read_message(first[0])
        third = await self.connect("LEAF", position=(1, 37, 16, 15))
        await read_message(first[0])
        await read_message(second[0])
        await self.direct_message(third, type="link_join", linkType=0x1133)
        self.assertEqual((await read_message(third[0]))["type"], "link_waiting")

        await self.direct_message(first, type="direct_invite", target=second[2]["playerId"], activity="trade")
        sent = await read_message(first[0])
        offer = await read_message(second[0])
        self.assertEqual((sent["type"], offer["type"], offer["activity"]), ("direct_sent", "direct_offer", "trade"))
        self.assertEqual(offer["peer"]["playerId"], first[2]["playerId"])
        token = sent["token"]
        await self.direct_message(third, type="direct_reply", token=token, accept=True)
        await self.direct_message(first, type="link_join", linkType=0x1133, directToken=token)
        self.assertEqual((await read_message(first[0]))["type"], "link_join_failed")
        await self.direct_message(second, type="direct_reply", token=token, accept=True)
        for client in (first, second):
            self.assertEqual((await read_message(client[0]))["type"], "direct_ready")
        await self.direct_message(second, type="link_join", linkType=0x1133, directToken=token)
        self.assertEqual((await read_message(second[0]))["type"], "link_waiting")
        await self.direct_message(first, type="link_join", linkType=0x1133, directToken=token)
        for slot, client in enumerate((first, second)):
            ready = await read_message(client[0])
            self.assertEqual((ready["type"], ready["playerSlot"]), ("link_ready", slot))
            self.assertEqual([p["playerId"] for p in ready["players"]], [first[2]["playerId"], second[2]["playerId"]])

    async def test_overworld_invites_require_neighbors_and_allow_declining(self):
        first = await self.connect("RED", position=(1, 37, 11, 15))
        second = await self.connect("BLUE", position=(1, 38, 12, 15))
        await read_message(first[0])
        await self.direct_message(first, type="direct_invite", target=second[2]["playerId"], activity="battle")
        self.assertEqual((await read_message(first[0]))["reason"], "unavailable")

        await self.direct_message(second, type="move", seq=1, mapGroup=1, mapNum=37, x=12, y=15, facing=1)
        await read_message(second[0])
        await read_message(first[0])
        await self.direct_message(first, type="direct_invite", target=second[2]["playerId"], activity="battle")
        await read_message(first[0])
        offer = await read_message(second[0])
        await self.direct_message(second, type="direct_reply", token=offer["token"], accept=False)
        for client in (first, second):
            self.assertEqual((await read_message(client[0]))["type"], "direct_closed")
            await self.direct_message(client, type="heartbeat")
            self.assertEqual((await read_message(client[0]))["type"], "pong")

    async def test_leaving_a_map_cancels_an_accepted_invitation_and_its_waiting_link(self):
        a = await self.connect("RED", position=(1, 37, 11, 15))
        b = await self.connect("BLUE", position=(1, 37, 12, 15))
        await read_message(a[0])
        await self.direct_message(a, type="direct_invite", target=b[2]["playerId"], activity="battle")
        sent, offer = await asyncio.gather(read_message(a[0]), read_message(b[0]))
        self.assertEqual(sent["token"], offer["token"])
        token = sent["token"]
        await self.direct_message(b, type="direct_reply", token=token, accept=True)
        await asyncio.gather(read_message(a[0]), read_message(b[0]))
        await self.direct_message(a, type="link_join", linkType=0x2233, directToken=token)
        self.assertEqual((await read_message(a[0]))["type"], "link_waiting")
        await self.direct_message(b, type="move", seq=1, mapGroup=1, mapNum=38, x=12, y=15, facing=1)
        self.assertEqual((await read_message(a[0]))["type"], "link_join_failed")
        for client in (a, b):
            self.assertEqual((await read_message(client[0]))["reason"], "moved_away")
        self.assertFalse(self.server.link_waiting)
        self.assertFalse(self.server.direct_invitations)

    async def test_link_session_waits_for_matching_partner_and_assigns_slots(self):
        first = await self.connect("ASH")
        second = await self.connect("MISTY")
        await read_message(first[0])  # player_joined for MISTY

        first_ready, second_ready = await self._join_link_session(first, second, 0x2233)
        self.assertEqual(first_ready["sessionId"], second_ready["sessionId"])
        self.assertEqual(first_ready["linkType"], 0x2233)
        self.assertEqual(second_ready["playerCount"], 2)
        self.assertEqual(
            {first_ready["playerSlot"], second_ready["playerSlot"]},
            {0, 1},
        )
        self.assertEqual(len(first_ready["players"]), 2)

    async def test_trade_center_connecting_link_type_matches_two_players(self):
        first = await self.connect("ASH")
        second = await self.connect("MISTY")
        await read_message(first[0])

        first_ready, second_ready = await self._join_link_session(first, second, 0x1122)
        self.assertEqual(first_ready["linkType"], 0x1122)
        self.assertEqual(second_ready["linkType"], 0x1122)
        self.assertEqual({first_ready["playerCount"], second_ready["playerCount"]}, {2})

    async def test_reopened_trade_stays_with_the_original_partner(self):
        clients = []
        for name in ("RED", "BLUE", "LEAF", "GREEN"):
            client = await self.connect(name)
            for previous in clients:
                await read_message(previous[0])
            clients.append(client)

        for a, b in ((clients[0], clients[1]), (clients[2], clients[3])):
            await self._join_link_session(a, b, 0x1133)
            a[1].write(b'{"type":"link_leave"}\n')
            await a[1].drain()
            self.assertEqual((await read_message(a[0]))["type"], "link_end")
            self.assertEqual((await read_message(b[0]))["type"], "link_end")
            self.assertEqual((await read_message(a[0]))["type"], "link_left")

        # Both guests arrive first. Equal activity types must preserve the
        # original partner and leader slots.
        for lead in clients[1::2]:
            lead[1].write(b'{"type":"link_join","linkType":4420}\n')
            await lead[1].drain()
            self.assertEqual((await read_message(lead[0]))["type"], "link_waiting")
        for lead, partner in ((clients[1], clients[0]), (clients[3], clients[2])):
            partner[1].write(b'{"type":"link_join","linkType":4420}\n')
            await partner[1].drain()
            ready = await read_message(partner[0])
            self.assertEqual(ready["type"], "link_ready")
            self.assertEqual(ready["playerSlot"], 0)
            self.assertEqual({player["playerId"] for player in ready["players"]},
                             {lead[2]["playerId"], partner[2]["playerId"]})

    async def test_trade_flash_save_has_a_bounded_transport_pause(self):
        first = await self.connect("ASH")
        second = await self.connect("MISTY")
        await read_message(first[0])
        await self._join_link_session(first, second, 0x1133)
        first[1].write(b'{"type":"link_leave"}\n')
        await first[1].drain()
        await read_message(first[0])
        await read_message(second[0])
        await read_message(first[0])
        ready, _ = await self._join_link_session(first, second, 0x1144)
        session_id = ready["sessionId"]

        first[1].write(json.dumps({"type": "link_saving", "sessionId": session_id,
                                    "saving": True}).encode() + b'\n{"type":"heartbeat"}\n')
        await first[1].drain()
        self.assertEqual((await read_message(first[0]))["type"], "pong")
        link = self.server.link_sessions[session_id]
        link.last_progress_at = time.monotonic() - 12
        await asyncio.sleep(.3)
        self.assertIn(session_id, self.server.link_sessions)
        link.save_deadlines[first[2]["playerId"]] = time.monotonic() - 1
        for reader, _, _ in (first, second):
            event = await read_message(reader)
            self.assertEqual(event["reason"], "link_progress_timeout")

    async def test_trade_continuation_aborts_without_its_original_partner(self):
        first = await self.connect("ASH")
        second = await self.connect("MISTY")
        await read_message(first[0])
        await self._join_link_session(first, second, 0x1133)
        first[1].write(b'{"type":"link_leave"}\n')
        await first[1].drain()
        self.assertEqual((await read_message(first[0]))["type"], "link_end")
        self.assertEqual((await read_message(second[0]))["type"], "link_end")
        self.assertEqual((await read_message(first[0]))["type"], "link_left")

        first[1].write(b'{"type":"link_join","linkType":4420,"requestId":2}\n')
        await first[1].drain()
        self.assertEqual((await read_message(first[0]))["type"], "link_waiting")
        self.server.sessions[first[2]["playerId"]].link_queued_at = time.monotonic() - 20
        self.assertEqual(await read_message(first[0]), {
            "type": "link_join_failed", "requestId": 2, "reason": "link_continuation_timeout",
        })
        self.assertFalse(self.server.link_waiting)

        second[1].close()
        await second[1].wait_closed()
        self.assertEqual((await read_message(first[0]))["type"], "player_left")
        first[1].write(b'{"type":"link_join","linkType":4420,"requestId":3}\n{"type":"heartbeat"}\n')
        await first[1].drain()
        self.assertEqual(await read_message(first[0]), {
            "type": "link_join_failed", "requestId": 3, "reason": "link_partner_unavailable",
        })
        self.assertEqual((await read_message(first[0]))["type"], "pong")

    async def test_link_frame_waits_for_all_players_and_broadcasts_slot_order(self):
        first = await self.connect("ASH")
        second = await self.connect("MISTY")
        await read_message(first[0])
        first_ready, second_ready = await self._join_link_session(first, second)
        session_id = first_ready["sessionId"]

        first_words = [0x2222, 0x1133, 1, 2, 3, 4, 5, 6]
        first[1].write(json.dumps({
            "type": "link_frame",
            "sessionId": session_id,
            "seq": 1,
            "words": first_words,
        }).encode("utf-8") + b"\n")
        await first[1].drain()
        first_ack = await read_message(first[0])
        self.assertEqual(first_ack["type"], "link_frame_ack")
        self.assertEqual(self.server.link_sessions[session_id].next_frame_sequence, 1)
        self.assertEqual(
            self.server.link_sessions[session_id].frame_buffers[1][first_ready["players"][first_ready["playerSlot"]]["playerId"]],
            first_words,
        )

        second_words = [0xCAFE, 0, 0, 0, 0, 0, 0, 0]
        second[1].write(json.dumps({
            "type": "link_frame",
            "sessionId": session_id,
            "seq": 1,
            "words": second_words,
        }).encode("utf-8") + b"\n")
        await second[1].drain()

        second_ack = await read_message(second[0])
        first_frame = await read_message(first[0])
        second_frame = await read_message(second[0])
        self.assertEqual(second_ack["type"], "link_frame_ack")
        expected_commands = [None, None]
        expected_commands[first_ready["playerSlot"]] = first_words
        expected_commands[second_ready["playerSlot"]] = second_words
        expected = {
            "type": "link_frame",
            "sessionId": session_id,
            "seq": 1,
            "playerCount": 2,
            "commands": expected_commands,
        }
        self.assertEqual(first_frame, expected)
        self.assertEqual(second_frame, expected)
        self.assertEqual(self.server.link_sessions[session_id].next_frame_sequence, 2)

    async def test_cable_frames_remain_ordered_across_concurrent_writers(self):
        first = await self.connect("ASH")
        second = await self.connect("MISTY")
        await read_message(first[0])
        ready, _ = await self._join_link_session(first, second)
        session_id = ready["sessionId"]

        async def send(client, slot):
            for sequence in range(1, 25):
                client[1].write(json.dumps({
                    "type": "link_frame", "sessionId": session_id, "seq": sequence,
                    "words": [sequence, slot] + [0] * 6,
                }).encode() + b"\n")
                await client[1].drain()

        await asyncio.gather(send(first, 0), send(second, 1))
        for reader, _, _ in (first, second):
            messages = [await read_message(reader) for _ in range(48)]
            frames = [message for message in messages if message["type"] == "link_frame"]
            self.assertEqual([frame["seq"] for frame in frames], list(range(1, 25)))
            for sequence, frame in enumerate(frames, 1):
                self.assertEqual(frame["commands"], [[sequence, slot] + [0] * 6 for slot in (0, 1)])
        self.assertEqual(self.server.link_sessions[session_id].frame_buffers, {})

    async def test_sequence_gap_ends_only_cable_session(self):
        first = await self.connect("ASH")
        second = await self.connect("MISTY")
        await read_message(first[0])
        ready, _ = await self._join_link_session(first, second)
        session_id = ready["sessionId"]
        frame = {"type": "link_frame", "sessionId": session_id, "seq": 2, "words": [0] * 8}
        first[1].write(json.dumps(frame).encode() + b"\n")
        await first[1].drain()
        for reader, _, _ in (first, second):
            event = await read_message(reader)
            self.assertEqual(event["type"], "link_end")
            self.assertEqual(event["reason"], "link_sequence_mismatch")

        # A frame already sent for the same session must not kick a trainer
        # out of the overworld if it arrives after the other peer has left.
        second[1].write(json.dumps(frame).encode() + b'\n{"type":"heartbeat"}\n')
        await second[1].drain()
        self.assertEqual((await read_message(second[0]))["type"], "pong")
        self.assertEqual(len(self.server.sessions), 2)

    async def test_stalled_rom_expires_cable_session_with_both_world_clients_alive(self):
        first = await self.connect("ASH")
        second = await self.connect("MISTY")
        await read_message(first[0])
        ready, _ = await self._join_link_session(first, second)
        self.server.link_sessions[ready["sessionId"]].last_progress_at = time.monotonic() - 10
        for reader, _, _ in (first, second):
            event = await read_message(reader)
            self.assertEqual(event["reason"], "link_progress_timeout")
        self.assertEqual(len(self.server.sessions), 2)

    async def test_join_code_is_checked_before_allocating_a_player(self):
        self.server.join_code = "a private room code"
        _, _, result = await self.connect("ASH")
        self.assertEqual(result["code"], "access_denied")
        self.assertEqual(len(self.server.sessions), 0)

    async def test_mismatched_link_types_do_not_pair_players(self):
        first = await self.connect("ASH")
        second = await self.connect("MISTY")
        await read_message(first[0])

        first[1].write(b'{"type":"link_join","linkType":8755}\n')
        await first[1].drain()
        first_waiting = await read_message(first[0])

        second[1].write(b'{"type":"link_join","linkType":8772}\n')
        await second[1].drain()
        second_waiting = await read_message(second[0])

        self.assertEqual(first_waiting["type"], "link_waiting")
        self.assertEqual(second_waiting["type"], "link_waiting")
        self.assertEqual(len(self.server.link_sessions), 0)
        self.assertEqual(sum(map(len, self.server.link_waiting.values())), 2)

    async def test_four_player_multi_battle_waits_for_all_four_players(self):
        first = await self.connect("ASH")
        second = await self.connect("MISTY")
        await read_message(first[0])
        third = await self.connect("BROCK")
        await read_message(first[0])
        await read_message(second[0])
        fourth = await self.connect("TRACE")
        await read_message(first[0])
        await read_message(second[0])
        await read_message(third[0])

        clients = [first, second, third, fourth]
        for client in clients[:3]:
            client[1].write(b'{"type":"link_join","linkType":8789}\n')
            await client[1].drain()
            waiting = await read_message(client[0])
            self.assertEqual(waiting["type"], "link_waiting")
            self.assertEqual(waiting["requiredPlayers"], 4)

        fourth[1].write(b'{"type":"link_join","linkType":8789}\n')
        await fourth[1].drain()
        ready = [await read_message(client[0]) for client in clients]
        self.assertTrue(all(message["type"] == "link_ready" for message in ready))
        self.assertEqual({message["playerSlot"] for message in ready}, {0, 1, 2, 3})
        self.assertEqual({message["sessionId"] for message in ready}, {ready[0]["sessionId"]})

    async def test_multi_battle_reopens_with_four_players_in_original_slots(self):
        clients = []
        for name in ("RED", "BLUE", "LEAF", "GREEN"):
            client = await self.connect(name)
            for previous in clients:
                await read_message(previous[0])
            clients.append(client)

        for index, (reader, writer, _) in enumerate(clients):
            writer.write(b'{"type":"link_join","linkType":8789}\n')
            await writer.drain()
            if index < 3:
                self.assertEqual((await read_message(reader))["type"], "link_waiting")
        for index, (reader, _, _) in enumerate(clients):
            self.assertEqual((await read_message(reader))["playerSlot"], index)

        clients[0][1].write(b'{"type":"link_leave"}\n')
        await clients[0][1].drain()
        for reader, _, _ in clients:
            self.assertEqual((await read_message(reader))["type"], "link_end")
        self.assertEqual((await read_message(clients[0][0]))["type"], "link_left")

        for index, (reader, writer, _) in enumerate(reversed(clients)):
            writer.write(b'{"type":"link_join","linkType":8721}\n')
            await writer.drain()
            if index < 3:
                waiting = await read_message(reader)
                self.assertEqual(waiting["type"], "link_waiting")
                self.assertEqual(waiting["requiredPlayers"], 4)
        for index, (reader, _, _) in enumerate(clients):
            ready = await read_message(reader)
            self.assertEqual(ready["type"], "link_ready")
            self.assertEqual(ready["playerSlot"], index)
            self.assertEqual(ready["playerCount"], 4)

    async def test_disconnect_ends_active_link_session_for_remaining_partner(self):
        first = await self.connect("ASH")
        second = await self.connect("MISTY")
        await read_message(first[0])
        await self._join_link_session(first, second)

        second[1].close()
        await second[1].wait_closed()
        ended = await read_message(first[0])
        self.assertEqual(ended["type"], "link_end")
        self.assertEqual(ended["reason"], "player_disconnected")
        self.assertEqual(len(self.server.link_sessions), 0)

    async def test_battle_challenge_can_be_accepted_by_invited_player(self):
        challenger = await self.connect("ASH")
        target = await self.connect("MISTY")
        await read_message(challenger[0])  # player_joined

        challenger[1].write(json.dumps({
            "type": "battle_challenge",
            "targetPlayerId": target[2]["playerId"],
        }).encode("utf-8") + b"\n")
        await challenger[1].drain()

        sent = await read_message(challenger[0])
        invite = await read_message(target[0])
        self.assertEqual(sent["type"], "battle_challenge_sent")
        self.assertEqual(invite["type"], "battle_invite")
        self.assertEqual(invite["battleId"], sent["battleId"])

        target[1].write(json.dumps({
            "type": "battle_response",
            "battleId": invite["battleId"],
            "accept": True,
        }).encode("utf-8") + b"\n")
        await target[1].drain()

        first_event = await read_message(challenger[0])
        second_event = await read_message(target[0])
        self.assertEqual(first_event["type"], "battle_negotiated")
        self.assertEqual(second_event, first_event)
        self.assertEqual(first_event["transport"], "not_yet_attached")

    async def test_battle_challenge_can_be_declined(self):
        challenger = await self.connect("ASH")
        target = await self.connect("MISTY")
        await read_message(challenger[0])

        challenger[1].write(json.dumps({
            "type": "battle_challenge",
            "targetPlayerId": target[2]["playerId"],
        }).encode("utf-8") + b"\n")
        await challenger[1].drain()
        sent = await read_message(challenger[0])
        invite = await read_message(target[0])

        target[1].write(json.dumps({
            "type": "battle_response",
            "battleId": invite["battleId"],
            "accept": False,
        }).encode("utf-8") + b"\n")
        await target[1].drain()

        declined = await read_message(challenger[0])
        acknowledged = await read_message(target[0])
        self.assertEqual(declined, {"type": "battle_declined", "battleId": sent["battleId"]})
        self.assertEqual(acknowledged, {
            "type": "battle_response_ack",
            "battleId": sent["battleId"],
            "accepted": False,
        })

    async def test_only_invited_player_can_accept_battle(self):
        challenger = await self.connect("ASH")
        target = await self.connect("MISTY")
        third = await self.connect("BROCK")
        await read_message(challenger[0])
        await read_message(challenger[0])
        await read_message(target[0])

        challenger[1].write(json.dumps({
            "type": "battle_challenge",
            "targetPlayerId": target[2]["playerId"],
        }).encode("utf-8") + b"\n")
        await challenger[1].drain()
        sent = await read_message(challenger[0])
        await read_message(target[0])

        third[1].write(json.dumps({
            "type": "battle_response",
            "battleId": sent["battleId"],
            "accept": True,
        }).encode("utf-8") + b"\n")
        await third[1].drain()
        error = await read_message(third[0])
        self.assertEqual(error["type"], "error")
        self.assertEqual(error["code"], "not_battle_target")

    async def test_invalid_coordinates_are_rejected(self):
        first = await self.connect("ASH")
        first[1].write(json.dumps({
            "type": "move", "seq": 1,
            "mapGroup": 0, "mapNum": 1, "x": 999, "y": 0, "facing": 1,
        }).encode("utf-8") + b"\n")
        await first[1].drain()
        response = await read_message(first[0])
        self.assertEqual(response["type"], "error")
        self.assertEqual(response["code"], "invalid_field")


if __name__ == "__main__":
    unittest.main(verbosity=2)
