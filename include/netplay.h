#ifndef GUARD_NETPLAY_H
#define GUARD_NETPLAY_H

#include "global.h"

#define NETPLAY_MAILBOX_MAGIC 0x4B4E544F
#define NETPLAY_MAILBOX_VERSION 4
#define NETPLAY_LEGACY_SLOTS 3
#define NETPLAY_REMOTE_PLAYER_COUNT 19
#define NETPLAY_ROSTER_MAGIC 0x54534F52
#define NETPLAY_WATCHABLE 0x80
#define NETPLAY_PLAYER_STATE_READY (1 << 0)
#define NETPLAY_PLAYER_STATE_RUNNING (1 << 1)
#define NETPLAY_PLAYER_STATE_LINK (1 << 2)

/*
 * This structure is shared with the desktop bridge through the mGBA GDB
 * memory interface. Keep its field order and size stable: the bridge decodes
 * the mailbox as a packed little-endian 64-byte record.
 */
struct NetplayPlayerState
{
    u8 active;
    u8 gender;
    u8 facing;
    u8 mapGroup;
    u8 mapNum;
    u8 x;
    u8 y;
    u8 reserved;
    u32 playerIdHash;
};

struct NetplayMailbox
{
    u32 magic;
    u16 version;
    u16 size;
    volatile u32 localSequence;
    volatile u32 remoteSequence;
    struct NetplayPlayerState local;
    struct NetplayPlayerState remote[NETPLAY_LEGACY_SLOTS];
};

struct NetplayLabel
{
    u8 name[7]; // ASCII, padded with zeroes
    u8 colour;  // high bit means this trainer has a live battle
};

struct __attribute__((packed)) NetplayBattler
{
    u16 species;
    u16 move;
    u8 level;
    u8 hpPercent;
};

struct NetplayBattleView
{
    u8 count;
    u8 turn;
    u8 outcome;
    u8 opponentColour; // colour + 1, or zero outside a two-player link battle
    struct NetplayBattler mons[4];
};

// The remote sequence in the original mailbox covers bytes 8..387 too.
// Only the game writes the final 32 bytes (selected trainer and local view).
struct NetplayRoster
{
    u32 magic;
    u16 version;
    u16 size;
    u8 online;
    u8 padding[3];
    struct NetplayPlayerState extra[NETPLAY_REMOTE_PLAYER_COUNT - NETPLAY_LEGACY_SLOTS];
    struct NetplayLabel labels[NETPLAY_REMOTE_PLAYER_COUNT];
    u32 watchedPlayer;
    struct NetplayBattleView remoteBattle;
    u32 focus;
    struct NetplayBattleView localBattle;
};

#define NETPLAY_LINK_MAILBOX_MAGIC 0x4B4C4E54
#define NETPLAY_LINK_MAILBOX_VERSION 6
#define NETPLAY_LINK_QUEUE_CAPACITY 16

#define NETPLAY_LINK_GAME_JOIN_REQUESTED (1 << 0)
#define NETPLAY_LINK_GAME_SAVING (1 << 1)

#define NETPLAY_LINK_BRIDGE_CONNECTED (1 << 0)
#define NETPLAY_LINK_BRIDGE_WAITING (1 << 1)
#define NETPLAY_LINK_BRIDGE_SESSION_READY (1 << 2)
#define NETPLAY_LINK_BRIDGE_SESSION_FAILED (1 << 3)
#define NETPLAY_LINK_BRIDGE_HEARTBEAT (1 << 4)

struct NetplayLinkTxPacket
{
    u16 words[8];
};

struct NetplayLinkRxPacket
{
    u16 words[4][8];
};

/*
 * A second EWRAM mailbox carries native FireRed link-cable command frames.
 * The game owns gameFlags, txWriteSequence, rxReadSequence and
 * sessionGeneration. The desktop bridge owns bridgeFlags, playerSlot,
 * playerCount, txReadSequence and rxWriteSequence. Keeping producer/consumer
 * counters separate avoids read-modify-write races between the two processes.
 */
struct NetplayLinkMailbox
{
    u32 magic;
    u16 version;
    u16 size;
    volatile u32 gameFlags;
    volatile u32 bridgeFlags;
    volatile u16 requestedLinkType;
    volatile u8 playerSlot;
    volatile u8 playerCount;
    volatile u32 txWriteSequence;
    volatile u32 txReadSequence;
    volatile u32 rxWriteSequence;
    volatile u32 rxReadSequence;
    volatile u32 sessionGeneration;
    struct NetplayLinkTxPacket tx[NETPLAY_LINK_QUEUE_CAPACITY];
    struct NetplayLinkRxPacket rx[NETPLAY_LINK_QUEUE_CAPACITY];
};

extern volatile struct NetplayRoster gNetplayRoster;
const struct NetplayLabel *Netplay_GetLabel(u8 slot);
void Netplay_PublishBattle(void);
void Netplay_OpenWatch(void);
bool8 Netplay_IsWatching(void);
u8 Netplay_CreateAvatar(u8 slot, u8 gender, void (*callback)(struct Sprite *));
void Netplay_RemoveLabel(struct Sprite *avatar);
void Netplay_BeginLabels(void);
void Netplay_DrawLabel(struct Sprite *avatar, u8 slot);
void Netplay_EndLabels(void);
extern volatile struct NetplayMailbox gNetplayMailbox;
extern volatile struct NetplayLinkMailbox gNetplayLinkMailbox;

#define NETPLAY_DIRECT_MAILBOX_MAGIC 0x444C4E54

struct NetplayDirectMailbox
{
    u32 magic;
    u32 commandSequence;
    u32 command;
    u32 argument;
    u32 linkToken;
    u32 eventSequence;
    u32 event;
    u32 eventToken;
    u32 activity;
    u32 peer;
};

enum { NETPLAY_DIRECT_BATTLE = 1, NETPLAY_DIRECT_TRADE };

extern volatile struct NetplayDirectMailbox gNetplayDirectMailbox;
bool8 Netplay_TryInteract(s16 x, s16 y, u8 elevation);
void Netplay_PollDirect(void);
bool8 Netplay_IsDirectActivity(void);
void Netplay_ClearDirectActivity(void);

void Netplay_Init(void);
void Netplay_Update(void);
bool8 Netplay_LinkCanStart(void);
bool8 Netplay_LinkBegin(u16 linkType);
void Netplay_LinkEnd(void);
void Netplay_LinkSetSaving(bool8 saving);
bool8 Netplay_TakeBattleSaveMode(void);
bool8 Netplay_LinkHasFailed(void);
bool8 Netplay_LinkGetSession(u8 *localId, u8 *playerCount);
bool8 Netplay_LinkPushFrame(const u16 *words);
bool8 Netplay_LinkPopFrame(struct NetplayLinkRxPacket *frame);
u32 Netplay_LinkGetTxPending(void);
u32 Netplay_LinkGetRxPending(void);

#endif // GUARD_NETPLAY_H
