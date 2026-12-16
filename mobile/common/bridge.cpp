/* SPDX-License-Identifier: MIT */
#include "bridge.h"
#include "nlohmann/json.hpp"
#include "picosha2.h"

#include <algorithm>
#include <array>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <deque>
#include <fstream>
#include <mutex>
#include <poll.h>
#include <stdexcept>
#include <string>
#include <arpa/inet.h>
#include <netinet/tcp.h>
#include <fcntl.h>
#include <sys/socket.h>
#include <unistd.h>

namespace {
using Json = nlohmann::json;
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
using Frame = std::array<uint16_t, 32>;
using Player = std::array<uint8_t, 12>;

constexpr size_t presenceOffset = 0x397e8;
constexpr size_t cableOffset = 0x39828;
constexpr size_t directOffset = 0x39d50;
// Roster v1 extends the old three-slot mailbox without moving cable/direct.
constexpr size_t rosterOffset = directOffset + 40;
constexpr size_t rosterSize = 420, remoteCount = 19, legacyCount = 3;
constexpr size_t labelOffset = 204, viewOffset = 356, focusOffset = 388;
constexpr size_t battleSize = 28;
constexpr size_t lineLimit = 16384;
constexpr size_t queueLimit = 64;
constexpr unsigned ringCount = 16;
constexpr unsigned receiveWindow = 2 * ringCount;
constexpr unsigned connected = 1, waiting = 2, ready = 4, failed = 8, heartbeat = 16;

template<class T> T read(const uint8_t *p) {
    T value = 0;
    for (size_t i = 0; i < sizeof(T); ++i)
        value |= static_cast<T>(static_cast<uint32_t>(p[i]) << (i * 8));
    return value;
}

template<class T> void write(uint8_t *p, T value) {
    for (size_t i = 0; i < sizeof(T); ++i)
        p[i] = static_cast<uint8_t>(static_cast<uint32_t>(value) >> (i * 8));
}

bool validMailboxes(const uint8_t *p, size_t size) {
    return p && size >= directOffset + 40
        && read<uint32_t>(p + presenceOffset) == 0x4b4e544f
        && read<uint32_t>(p + presenceOffset + 4) == (64u << 16 | 4)
        && read<uint32_t>(p + cableOffset) == 0x4b4c4e54
        && read<uint32_t>(p + cableOffset + 4) == (1320u << 16 | 6)
        && read<uint32_t>(p + directOffset) == 0x444c4e54;
}

uint8_t *rosterFor(uint8_t *ram, size_t size) {
    if (size < rosterOffset + rosterSize) return nullptr;
    auto *p = ram + rosterOffset;
    return read<uint32_t>(p) == 0x54534f52 && read<uint32_t>(p + 4) == (rosterSize << 16 | 1) ? p : nullptr;
}

uint32_t hashPlayer(const std::string &id) {
    std::array<uint8_t, 32> digest{};
    picosha2::hash256(id.begin(), id.end(), digest.begin(), digest.end());
    return read<uint32_t>(digest.data());
}

unsigned number(const Json &value, unsigned max) {
    if (!value.is_number_integer() || value < 0 || value > max)
        throw std::runtime_error("Invalid server packet");
    return value.get<unsigned>();
}

Json position(const Player &p) {
    return {{"mapGroup", p[3]}, {"mapNum", p[4]}, {"x", p[5]}, {"y", p[6]},
            {"facing", p[2]}, {"flags", p[7] & 6}};
}

struct Bridge {
    std::string host, name, path, message = "Offline";
    unsigned port = 0, gender = 0;
    int fd = -1;
    enum Phase { offline, connecting, hello, online } phase = offline;
    Clock::time_point deadline{}, retry{}, lastTraffic{}, lastMove{}, lastHeartbeat{};
    Clock::time_point lastActiveCable{};
    std::string incoming, outgoing, self, session;
    Json identity, players = Json::object();
    Player previous{};
    std::array<std::string, remoteCount> slots{};
    bool supportsView = false;
    std::string lastView;
    Clock::time_point lastViewSent{};
    std::deque<Frame> frames;
    uint32_t moveSeq = 0, generation = 0, commandSeq = 0, request = 0;
    uint32_t lastFrame = 0, txCursor = 0, rxCursor = 0;
    unsigned playerSlot = 255, playerCount = 0, type = 0;
    bool requested = false, linkFailed = false, ending = false, saving = false, observed = false;
    bool pendingDirect = false;
    std::array<uint32_t, 4> directEvent{};

    void send(const Json &packet) {
        std::string line = packet.dump();
        if (line.size() > lineLimit || outgoing.size() + line.size() > 64 * 1024)
            throw std::runtime_error("Network queue is full");
        outgoing += line;
        outgoing += '\n';
    }

    void forgetLink() {
        requested = ending = saving = false;
        session.clear();
        frames.clear();
        lastFrame = txCursor = rxCursor = playerCount = type = 0;
        playerSlot = 255;
    }

    void close(const char *status, bool abortLink = true) {
        if (fd != -1) ::close(fd);
        fd = -1;
        phase = offline;
        lastActiveCable = {};
        retry = Clock::now() + 2s;
        message = status;
        if (abortLink && requested) linkFailed = true;
        forgetLink();
        players = Json::object();
        slots = {};
        supportsView = false;
        lastView.clear();
        incoming.clear();
        outgoing.clear();
        self.clear();
        moveSeq = request = 0;
        pendingDirect = true;
        directEvent = {};
    }

    void writeIdentity() {
        const std::string tmp = path + ".tmp";
        std::ofstream file(tmp, std::ios::trunc);
        file << identity.dump();
        file.close();
        if (!file || std::rename(tmp.c_str(), path.c_str()) != 0) std::remove(tmp.c_str());
    }

    void open(const Player &local, Clock::time_point now) {
        fd = socket(AF_INET, SOCK_STREAM, 0);
        if (fd == -1 || fcntl(fd, F_SETFL, O_NONBLOCK) == -1)
            throw std::runtime_error("Cannot open socket");
        const int enabled = 1;
        setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &enabled, sizeof(enabled));
#ifdef SO_NOSIGPIPE
        const int noSignal = 1;
        setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &noSignal, sizeof(noSignal));
#endif
        sockaddr_in addr{};
#ifdef __APPLE__
        addr.sin_len = sizeof(addr);
#endif
        addr.sin_family = AF_INET;
        addr.sin_port = htons(port);
        inet_pton(AF_INET, host.c_str(), &addr.sin_addr);
        if (connect(fd, reinterpret_cast<sockaddr *>(&addr), sizeof(addr)) != 0 && errno != EINPROGRESS)
            throw std::runtime_error("Server unreachable");
        phase = connecting;
        deadline = now + 5s;
        message = "Connecting";
        previous = local;
        Json helloPacket = {{"type", "hello"}, {"protocol", 1}, {"world", "kanto"},
                            {"trainer", {{"name", name}, {"gender", gender}}}, {"initialState", position(local)}};
        if (identity.is_object() && identity.value("host", "") == host && identity.value("port", 0u) == port) {
            helloPacket["playerId"] = identity.at("playerId");
            helloPacket["resumeToken"] = identity.at("resumeToken");
        }
        send(helloPacket);
    }

    void updatePlayer(const Json &player) {
        auto id = player.at("playerId").get<std::string>();
        if (id != self && id.size() <= 64 && player.value("online", true))
            players[id] = player;
        if (players.size() > remoteCount) throw std::runtime_error("Invalid player count");
    }

    void packet(const Json &p, Clock::time_point now) {
        const auto kind = p.at("type").get<std::string>();
        if (kind == "error") {
            auto code = p.value("code", "unknown");
            if (code == "resume_denied" && identity.is_object()) {
                identity = nullptr;
                std::remove(path.c_str());
            }
            close(("Server: " + code).c_str());
            return;
        }
        if (phase == hello) {
            if (kind != "welcome" || p.at("protocol") != 1)
                throw std::runtime_error("Incompatible server");
            self = p.at("playerId").get<std::string>();
            identity = {{"host", host}, {"port", port}, {"playerId", self},
                        {"resumeToken", p.at("resumeToken").get<std::string>()}};
            writeIdentity();
            supportsView = p.value("battleViewBytes", 0) == int(battleSize);
            phase = online;
            message = "Connected";
            lastMove = lastHeartbeat = now;
            for (const auto &player : p.at("players")) updatePlayer(player);
            return;
        }
        if (kind == "player_joined" || kind == "player_state") updatePlayer(p.at("player"));
        else if (kind == "player_left") players.erase(p.at("playerId").get<std::string>());
        else if (kind == "snapshot") {
            players = Json::object();
            for (const auto &player : p.at("players")) updatePlayer(player);
        } else if (kind == "link_ready" || kind == "link_join_failed") {
            if (!requested || p.value("requestId", 0u) != request) return;
            if (kind == "link_join_failed") {
                linkFailed = true;
                return;
            }
            playerCount = number(p.at("playerCount"), 4);
            if (playerCount < 2) throw std::runtime_error("Invalid cable slots");
            playerSlot = number(p.at("playerSlot"), playerCount - 1);
            session = p.at("sessionId").get<std::string>();
        } else if (kind == "link_end" && !session.empty() && p.at("sessionId") == session) {
            ending = true;
        } else if (kind == "link_frame" && !session.empty() && p.at("sessionId") == session) {
            if (p.at("seq") != ++lastFrame || p.at("playerCount") != playerCount)
                throw std::runtime_error("Cable frame out of order");
            Frame frame{};
            const auto &commands = p.at("commands");
            if (!commands.is_array() || commands.size() != playerCount)
                throw std::runtime_error("Invalid cable frame");
            for (unsigned i = 0; i < playerCount; ++i) {
                if (!commands[i].is_array() || commands[i].size() != 8)
                    throw std::runtime_error("Invalid cable command");
                for (unsigned j = 0; j < 8; ++j)
                    frame[i * 8 + j] = number(commands[i][j], 65535);
            }
            if (std::any_of(frame.begin(), frame.end(), [](uint16_t word) { return word != 0; })) {
                if (frames.size() == queueLimit) throw std::runtime_error("Cable receive overflow");
                frames.push_back(frame);
            }
        } else if (kind == "direct_offer" || kind == "direct_ready" || kind == "direct_closed" || kind == "direct_sent") {
            directEvent = {kind == "direct_offer" ? 1u : kind == "direct_ready" ? 2u : kind == "direct_closed" ? 3u : 4u,
                           number(p.at("token"), UINT32_MAX), p.value("activity", "") == "trade" ? 2u : 1u,
                           p.contains("peer") ? hashPlayer(p.at("peer").at("playerId").get<std::string>()) : 0u};
            pendingDirect = true;
        }
    }

    void flush() {
        if (!outgoing.empty()) {
#ifdef MSG_NOSIGNAL
            constexpr int flags = MSG_NOSIGNAL;
#else
            constexpr int flags = 0;
#endif
            const auto sent = ::send(fd, outgoing.data(), std::min(outgoing.size(), size_t{8192}), flags);
            if (sent > 0) outgoing.erase(0, static_cast<size_t>(sent));
            else if (sent == 0 || (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR))
                throw std::runtime_error("Disconnected");
        }
    }

    void pump(Clock::time_point now) {
        if (phase == connecting) {
            pollfd watch{fd, POLLOUT, 0};
            if (poll(&watch, 1, 0) <= 0) {
                if (now >= deadline) throw std::runtime_error("Connection timed out");
                return;
            }
            int error = 0;
            socklen_t size = sizeof(error);
            if (getsockopt(fd, SOL_SOCKET, SO_ERROR, &error, &size) != 0 || error)
                throw std::runtime_error("Server unreachable");
            phase = hello;
            lastTraffic = now;
        }
        if (phase == offline) return;
        if (phase == hello && now >= deadline) throw std::runtime_error("Server handshake timed out");
        if (now - lastTraffic > 15s) throw std::runtime_error("Server stopped responding");

        flush();
        char buffer[4096];
        for (unsigned i = 0; i < 4 && phase != offline; ++i) {
            const auto count = recv(fd, buffer, sizeof(buffer), 0);
            if (count == 0) throw std::runtime_error("Server disconnected");
            if (count < 0) {
                if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR) break;
                throw std::runtime_error("Network read failed");
            }
            lastTraffic = now;
            incoming.append(buffer, static_cast<size_t>(count));
            for (size_t end; (end = incoming.find('\n')) != std::string::npos && phase != offline;) {
                if (end > lineLimit) throw std::runtime_error("Oversized server packet");
                const auto line = incoming.substr(0, end);
                incoming.erase(0, end + 1);
                packet(Json::parse(line), now);
            }
            if (incoming.size() > lineLimit) throw std::runtime_error("Oversized server packet");
        }
        if (phase == online && now - lastHeartbeat >= 5s) {
            send({{"type", "heartbeat"}});
            send({{"type", "snapshot"}});
            lastHeartbeat = now;
        }
    }

    void publishBattle(const uint8_t *roster, Clock::time_point now) {
        if (!supportsView || now - lastViewSent < 100ms) return;
        const auto *view = roster + focusOffset + 4;
        std::string data;
        if (view[0] == 2 || view[0] == 4) {
            constexpr char hex[] = "0123456789abcdef";
            for (size_t i = 0; i < battleSize; ++i) {
                data += hex[view[i] >> 4];
                data += hex[view[i] & 15];
            }
        }
        if (data != lastView) {
            send({{"type", "battle_view"}, {"data", data}});
            lastView = data;
            lastViewSent = now;
        }
    }

    void publishPlayers(uint8_t *p, uint8_t *roster) {
        for (auto &id : slots)
            if (!id.empty() && !players.contains(id)) id.clear();
        for (auto it = players.begin(); it != players.end(); ++it) {
            if (std::find(slots.begin(), slots.end(), it.key()) != slots.end()) continue;
            auto free = std::find(slots.begin(), slots.end(), "");
            if (free != slots.end()) *free = it.key();
        }
        std::array<Player, legacyCount> remote{};
        std::array<uint8_t, focusOffset - 8> extension{};
        extension[0] = phase == online ? static_cast<uint8_t>(players.size() + 1) : 0;
        const auto focus = roster ? read<uint32_t>(roster + focusOffset) : 0;
        for (size_t i = 0; i < slots.size(); ++i) {
            if (slots[i].empty()) continue;
            const auto &person = players.at(slots[i]);
            Player state = {1, static_cast<uint8_t>(number(person.at("gender"), 1)),
                         static_cast<uint8_t>(number(person.at("facing"), 4)),
                         static_cast<uint8_t>(number(person.at("mapGroup"), 255)),
                         static_cast<uint8_t>(number(person.at("mapNum"), 255)),
                         static_cast<uint8_t>(number(person.at("x"), 255)),
                         static_cast<uint8_t>(number(person.at("y"), 255)),
                         static_cast<uint8_t>(number(person.value("flags", Json(0)), 6)), 0, 0, 0, 0};
            const auto hash = hashPlayer(slots[i]);
            write(state.data() + 8, hash);
            if (i < legacyCount) remote[i] = state;
            else std::memcpy(extension.data() + 4 + (i - legacyCount) * state.size(), state.data(), state.size());
            if (!roster) continue;
            auto *label = extension.data() + labelOffset - 8 + i * 8;
            const auto tag = person.value("tag", person.value("name", ""));
            std::memcpy(label, tag.data(), std::min(size_t{7}, tag.size()));
            label[7] = number(person.value("colour", Json(hash % 20)), 19);
            const auto data = person.value("battleView", "");
            if (data.size() == battleSize * 2 && data.find_first_not_of("0123456789abcdef") == std::string::npos) {
                label[7] |= 0x80;
                if (hash == focus && focus) {
                    auto *view = extension.data() + viewOffset - 8;
                    write(view, hash);
                    auto nibble = [](char c) { return c <= '9' ? c - '0' : c - 'a' + 10; };
                    for (size_t j = 0; j < battleSize; ++j)
                        view[4 + j] = (nibble(data[j * 2]) << 4) | nibble(data[j * 2 + 1]);
                }
            }
        }
        if (std::memcmp(p + 28, remote.data(), sizeof(remote)) != 0 ||
            (roster && std::memcmp(roster + 8, extension.data(), extension.size()) != 0)) {
            auto seq = read<uint32_t>(p + 12) & ~1u;
            write(p + 12, seq + 1u);
            std::memcpy(p + 28, remote.data(), sizeof(remote));
            if (roster) std::memcpy(roster + 8, extension.data(), extension.size());
            write(p + 12, seq + 2u);
        }
    }

    void publishInvitation(uint8_t *p) {
        if (pendingDirect) {
            for (size_t i = 0; i < directEvent.size(); ++i) write(p + 24 + i * 4, directEvent[i]);
            write(p + 20, read<uint32_t>(p + 20) + 1);
            pendingDirect = false;
        }
    }

    void invitations(uint8_t *p) {
        publishInvitation(p);
        const uint32_t seq = read<uint32_t>(p + 4);
        if (seq > commandSeq) {
            auto action = read<uint32_t>(p + 8), arg = read<uint32_t>(p + 12);
            if (action == 1 || action == 2) {
                std::string target;
                for (auto it = players.begin(); it != players.end(); ++it)
                    if (hashPlayer(it.key()) == arg) {
                        if (!target.empty()) { target.clear(); break; }
                        target = it.key();
                    }
                if (!target.empty()) send({{"type", "direct_invite"}, {"target", target},
                                           {"activity", action == 1 ? "battle" : "trade"}});
                else {
                    directEvent = {3, 0, 0, 0};
                    pendingDirect = true;
                }
            } else if (action == 3 || action == 4) {
                send({{"type", "direct_reply"}, {"token", arg}, {"accept", action == 3}});
            } else if (action == 5) send({{"type", "direct_cancel"}, {"token", arg}});
        }
        commandSeq = seq;
    }

    void clearRemote(uint8_t *ram, size_t size) {
        auto *link = ram + cableOffset;
        auto *direct = ram + directOffset;
        publishPlayers(ram + presenceOffset, rosterFor(ram, size));
        // Never replay an offer or command made before a disconnect or state load.
        commandSeq = read<uint32_t>(direct + 4);
        publishInvitation(direct);
        write(link + 12, (read<uint32_t>(link + 8) & 1) ? failed : 0);
        link[18] = 255;
        link[19] = 0;
    }

    void leaveCable() {
        if (requested && !ending) send({{"type", "link_leave"}});
        forgetLink();
    }

    void cable(uint8_t *p, uint32_t token) {
        const auto game = read<uint32_t>(p + 8), gen = read<uint32_t>(p + 36);
        auto flags = connected | ((read<uint32_t>(p + 12) ^ heartbeat) & heartbeat);
        const auto txWrite = read<uint32_t>(p + 20), txRead = read<uint32_t>(p + 24);
        auto rxWrite = read<uint32_t>(p + 28);
        const auto rxRead = read<uint32_t>(p + 32);
        if (generation != gen) {
            leaveCable();
            linkFailed = false;
            generation = gen;
        }
        if (!(game & 1)) {
            leaveCable();
            linkFailed = false;
        } else if ((!session.empty() && (txRead != txCursor || rxWrite != rxCursor ||
                                         txWrite - txRead > ringCount || rxWrite - rxRead > ringCount)) ||
                   (ending && frames.empty() && rxRead == rxWrite)) {
            leaveCable();
            linkFailed = true;
        }

        if ((game & 1) && !linkFailed) {
            if (!requested) {
                type = read<uint16_t>(p + 16);
                Json join = {{"type", "link_join"}, {"requestId", ++request}, {"linkType", type}};
                if (token) join["directToken"] = token;
                send(join);
                requested = true;
            }
            flags |= session.empty() ? waiting : ready;
            if (!session.empty() && !ending) {
                if (type == 0x1144 && saving != bool(game & 2)) {
                    saving = game & 2;
                    send({{"type", "link_saving"}, {"sessionId", session}, {"saving", saving}});
                }
                // Every command we send can release a reply from the server.
                // Leave room for replies already queued in the bridge and ROM
                // when FireRed temporarily stops reading during a transition.
                const auto pending = frames.size() + (rxWrite - rxRead);
                while (txCursor < txWrite && txCursor - lastFrame < ringCount
                    && pending + (txCursor - lastFrame) < receiveWindow) {
                    const auto *entry = p + 40 + (txCursor % ringCount) * 16;
                    std::array<uint16_t, 8> words{};
                    for (unsigned i = 0; i < words.size(); ++i) words[i] = read<uint16_t>(entry + 2 * i);
                    send({{"type", "link_frame"}, {"sessionId", session}, {"seq", ++txCursor}, {"words", words}});
                    write(p + 24, txCursor);
                }
            }
            while (!frames.empty() && rxWrite - rxRead < ringCount) {
                auto *entry = p + 296 + (rxWrite % ringCount) * 64;
                for (unsigned i = 0; i < 32; ++i) write(entry + 2 * i, frames.front()[i]);
                frames.pop_front();
                rxCursor = ++rxWrite;
                write(p + 28, rxWrite);
            }
        } else if (game & 1) {
            flags |= failed;
        }
        p[18] = playerSlot;
        p[19] = playerCount;
        write(p + 12, flags);
    }

    void frame(uint8_t *ram, size_t size) {
        if (!validMailboxes(ram, size)) {
            if (fd != -1) close("Waiting for the FireRed multiplayer ROM");
            else if (!host.empty()) message = "Waiting for the FireRed multiplayer ROM";
            observed = false;
            return;
        }
        auto *presence = ram + presenceOffset;
        auto *link = ram + cableOffset;
        auto *direct = ram + directOffset;
        const auto game = read<uint32_t>(link + 8);
        if (!observed) {
            observed = true;
            commandSeq = read<uint32_t>(direct + 4);
            generation = read<uint32_t>(link + 36);
            linkFailed = bool(game & 1);
        }
        if (!(game & 1)) linkFailed = false;
        Player local{};
        std::memcpy(local.data(), presence + 16, local.size());
        const auto now = Clock::now();
        const bool active = local[0] == 1 && (local[7] & 1);
        if (active && phase == online && (game & 1))
            lastActiveCable = now;
        // FireRed can clear the local overworld sprite before the next cable
        // phase opens. Keep the socket and pairing through that short handoff.
        const bool cableHandoff = phase == online && now - lastActiveCable < 2s;
        if (host.empty() || (!active && !cableHandoff)) {
            if (fd != -1) close(host.empty() ? "Offline" : "Waiting for the overworld");
            else message = host.empty() ? "Offline" : "Waiting for the overworld";
        } else {
            if (phase == offline && now >= retry) open(local, now);
            pump(now);
            if (phase == online) {
                if (active && local != previous && now - lastMove >= 40ms) {
                    Json move = position(local);
                    move["type"] = "move";
                    move["seq"] = ++moveSeq;
                    send(move);
                    previous = local;
                    lastMove = now;
                }
                auto *roster = rosterFor(ram, size);
                if (roster) publishBattle(roster, now);
                publishPlayers(presence, roster);
                invitations(direct);
                cable(link, read<uint32_t>(direct + 16));
                flush();
                return;
            }
        }
        clearRemote(ram, size);
    }
};

std::mutex gate;
Bridge bridge;
}

extern "C" int firered_configure(const char *host, unsigned port, const char *name, unsigned gender,
                                 const char *identity_file) {
    in_addr addr{};
    if (!host || !name || !identity_file || !*identity_file || port == 0 || port > 65535 ||
        gender > 1 || inet_pton(AF_INET, host, &addr) != 1 || std::strlen(name) > 7 || !*name ||
        std::strspn(name, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-") != std::strlen(name))
        return 0;
    std::lock_guard<std::mutex> lock(gate);
    bridge.close("Waiting for the overworld");
    bridge.host = host;
    bridge.port = port;
    bridge.name = name;
    bridge.gender = gender;
    bridge.path = identity_file;
    bridge.identity = nullptr;
    try {
        std::ifstream file(bridge.path);
        if (file) {
            auto saved = Json::parse(file);
            if (saved.contains("playerId") && saved["playerId"].is_string() &&
                saved.contains("resumeToken") && saved["resumeToken"].is_string() &&
                saved.value("host", "") == bridge.host && saved.value("port", 0u) == bridge.port)
                bridge.identity = saved;
        }
    } catch (const Json::exception &) {
        // A missing or corrupt identity is replaced after a successful welcome.
    }
    bridge.retry = {};
    return 1;
}

extern "C" void firered_disconnect() {
    std::lock_guard<std::mutex> lock(gate);
    bridge.host.clear();
    bridge.close("Offline");
}

extern "C" void firered_suspend() {
    std::lock_guard<std::mutex> lock(gate);
    bridge.close(bridge.host.empty() ? "Offline" : "Reconnecting when gameplay resumes");
}

extern "C" void firered_status(char *out, size_t capacity) {
    std::lock_guard<std::mutex> lock(gate);
    if (out && capacity) std::snprintf(out, capacity, "%s", bridge.message.c_str());
}

extern "C" int firered_peer_count() {
    std::lock_guard<std::mutex> lock(gate);
    return bridge.phase == Bridge::online ? static_cast<int>(bridge.players.size()) : -1;
}

extern "C" void firered_idle() {
    std::lock_guard<std::mutex> lock(gate);
    try {
        bridge.pump(Clock::now());
    } catch (const std::exception &error) {
        bridge.close(error.what());
    }
}

extern "C" void firered_frame(uint8_t *ram, size_t size) {
    std::lock_guard<std::mutex> lock(gate);
    try {
        bridge.frame(ram, size);
    } catch (const std::exception &error) {
        bridge.close(error.what());
        if (validMailboxes(ram, size)) bridge.clearRemote(ram, size);
    }
}

extern "C" void firered_reset(uint8_t *ram, size_t size) {
    std::lock_guard<std::mutex> lock(gate);
    bridge.close(bridge.host.empty() ? "Offline" : "Reconnecting after reset");
    bridge.observed = false;
    if (validMailboxes(ram, size)) bridge.clearRemote(ram, size);
}
