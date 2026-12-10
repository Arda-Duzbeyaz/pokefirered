#ifndef GUARD_NETPLAY_H
#define GUARD_NETPLAY_H

#include "global.h"

#define NETPLAY_MAILBOX_MAGIC 0x4B4E544F
#define NETPLAY_MAILBOX_VERSION 2
#define NETPLAY_REMOTE_PLAYER_COUNT 3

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
    struct NetplayPlayerState remote[NETPLAY_REMOTE_PLAYER_COUNT];
};

extern volatile struct NetplayMailbox gNetplayMailbox;

void Netplay_Init(void);
void Netplay_Update(void);

#endif // GUARD_NETPLAY_H
