#include "global.h"
#include "netplay.h"
#include "field_player_avatar.h"
#include "overworld.h"

EWRAM_DATA volatile struct NetplayMailbox gNetplayMailbox;
typedef char NetplayMailboxSizeMustBe52Bytes[(sizeof(struct NetplayMailbox) == 52) ? 1 : -1];

static bool8 sNetplayInitialized;
static u32 sLastRemoteSequence;
static struct NetplayPlayerState sLastPublishedState;
static struct NetplayPlayerState sRemotePlayers[NETPLAY_REMOTE_PLAYER_COUNT];

static void CopyPlayerState(
    volatile const struct NetplayPlayerState *source,
    struct NetplayPlayerState *destination)
{
    destination->active = source->active;
    destination->gender = source->gender;
    destination->facing = source->facing;
    destination->mapGroup = source->mapGroup;
    destination->mapNum = source->mapNum;
    destination->x = source->x;
    destination->y = source->y;
    destination->reserved = source->reserved;
    destination->playerIdHash = source->playerIdHash;
}

static void WritePlayerState(
    volatile struct NetplayPlayerState *destination,
    const struct NetplayPlayerState *source)
{
    destination->active = source->active;
    destination->gender = source->gender;
    destination->facing = source->facing;
    destination->mapGroup = source->mapGroup;
    destination->mapNum = source->mapNum;
    destination->x = source->x;
    destination->y = source->y;
    destination->reserved = source->reserved;
    destination->playerIdHash = source->playerIdHash;
}

void Netplay_Init(void)
{
    u8 i;

    gNetplayMailbox.magic = 0;
    gNetplayMailbox.version = NETPLAY_MAILBOX_VERSION;
    gNetplayMailbox.size = sizeof(struct NetplayMailbox);
    gNetplayMailbox.localSequence = 0;
    gNetplayMailbox.remoteSequence = 0;
    memset((void *)&gNetplayMailbox.local, 0, sizeof(gNetplayMailbox.local));
    for (i = 0; i < NETPLAY_REMOTE_PLAYER_COUNT; i++)
    {
        memset(&sRemotePlayers[i], 0, sizeof(sRemotePlayers[i]));
        memset((void *)&gNetplayMailbox.remote[i], 0, sizeof(gNetplayMailbox.remote[i]));
    }
    memset(&sLastPublishedState, 0, sizeof(sLastPublishedState));
    sLastRemoteSequence = 0;
    sNetplayInitialized = TRUE;

    /* Publish the magic last so the desktop bridge never sees a half-init. */
    gNetplayMailbox.magic = NETPLAY_MAILBOX_MAGIC;
}

static void PublishLocalPlayerState(void)
{
    struct NetplayPlayerState state;
    struct ObjectEvent *playerObject;
    u32 sequence;
    s16 x, y;
    s8 mapGroup, mapNum;

    memset(&state, 0, sizeof(state));
    if (gSaveBlock1Ptr == NULL || gPlayerAvatar.objectEventId >= OBJECT_EVENTS_COUNT)
        return;

    playerObject = &gObjectEvents[gPlayerAvatar.objectEventId];
    if (!playerObject->active)
        return;

    mapGroup = gSaveBlock1Ptr->location.mapGroup;
    mapNum = gSaveBlock1Ptr->location.mapNum;
    x = playerObject->currentCoords.x;
    y = playerObject->currentCoords.y;
    if (mapGroup < 0 || mapNum < 0 || x < 0 || x > 255 || y < 0 || y > 255)
        return;

    state.active = TRUE;
    state.gender = gPlayerAvatar.gender;
    state.facing = playerObject->facingDirection;
    if (state.facing < DIR_SOUTH || state.facing > DIR_EAST)
        state.facing = DIR_SOUTH;
    state.mapGroup = (u8)mapGroup;
    state.mapNum = (u8)mapNum;
    state.x = (u8)x;
    state.y = (u8)y;

    if (memcmp(&state, &sLastPublishedState, sizeof(state)) == 0)
        return;

    sequence = gNetplayMailbox.localSequence;
    if (sequence & 1)
        sequence++;
    gNetplayMailbox.localSequence = sequence + 1;
    WritePlayerState(&gNetplayMailbox.local, &state);
    gNetplayMailbox.localSequence = sequence + 2;
    sLastPublishedState = state;
}

static void ReadRemotePlayerStates(void)
{
    struct NetplayPlayerState snapshot[NETPLAY_REMOTE_PLAYER_COUNT];
    u32 sequenceBefore, sequenceAfter;
    u8 i;

    sequenceBefore = gNetplayMailbox.remoteSequence;
    if ((sequenceBefore & 1) || sequenceBefore == sLastRemoteSequence)
        return;

    for (i = 0; i < NETPLAY_REMOTE_PLAYER_COUNT; i++)
        CopyPlayerState(&gNetplayMailbox.remote[i], &snapshot[i]);

    sequenceAfter = gNetplayMailbox.remoteSequence;
    if (sequenceBefore != sequenceAfter || (sequenceAfter & 1))
        return;

    for (i = 0; i < NETPLAY_REMOTE_PLAYER_COUNT; i++)
        sRemotePlayers[i] = snapshot[i];
    sLastRemoteSequence = sequenceAfter;
}

static void UpdateRemotePlayerSprites(void)
{
    u8 i;
    u8 localMapGroup, localMapNum;

    if (gSaveBlock1Ptr == NULL)
        return;

    localMapGroup = (u8)gSaveBlock1Ptr->location.mapGroup;
    localMapNum = (u8)gSaveBlock1Ptr->location.mapNum;

    for (i = 0; i < NETPLAY_REMOTE_PLAYER_COUNT; i++)
    {
        const struct NetplayPlayerState *remote = &sRemotePlayers[i];
        if (!remote->active || remote->mapGroup != localMapGroup || remote->mapNum != localMapNum)
        {
            Overworld_RemoveNetplayTrainer(i);
            continue;
        }

        if (remote->gender > 1)
            continue;
        if (remote->facing < DIR_SOUTH || remote->facing > DIR_EAST)
            continue;

        Overworld_UpdateNetplayTrainer(i, remote->x, remote->y, remote->gender, remote->facing);
    }
}

void Netplay_Update(void)
{
    if (!sNetplayInitialized || gNetplayMailbox.magic != NETPLAY_MAILBOX_MAGIC)
        Netplay_Init();

    PublishLocalPlayerState();
    ReadRemotePlayerStates();
    UpdateRemotePlayerSprites();
}
