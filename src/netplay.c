#include "global.h"
#include "cable_club.h"
#include "event_data.h"
#include "field_message_box.h"
#include "netplay.h"
#include "link.h"
#include "field_player_avatar.h"
#include "main.h"
#include "overworld.h"
#include "pokemon.h"
#include "script.h"
#include "script_menu.h"
#include "task.h"
#include "constants/menu.h"

EWRAM_DATA volatile struct NetplayMailbox gNetplayMailbox;
EWRAM_DATA volatile struct NetplayLinkMailbox gNetplayLinkMailbox;
EWRAM_DATA volatile struct NetplayDirectMailbox gNetplayDirectMailbox;
typedef char NetplayMailboxSizeMustBe64Bytes[(sizeof(struct NetplayMailbox) == 64) ? 1 : -1];
typedef char NetplayLinkMailboxSizeMustBe1320Bytes[(sizeof(struct NetplayLinkMailbox) == 1320) ? 1 : -1];
typedef char NetplayLinkTxPacketSizeMustBe16Bytes[(sizeof(struct NetplayLinkTxPacket) == 16) ? 1 : -1];
typedef char NetplayLinkRxPacketSizeMustBe64Bytes[(sizeof(struct NetplayLinkRxPacket) == 64) ? 1 : -1];

static bool8 sNetplayInitialized;
static bool8 sNetplayBattleSave;
static u8 sDirectActivity;
static u32 sDirectEventSequence;
static u32 sDirectMenuArgument;
static u32 sDirectWaitingToken;
static u16 sDirectWaitFrames;

enum
{
    DIRECT_ACCEPT = 3,
    DIRECT_DECLINE,
    DIRECT_CANCEL,
};

enum
{
    DIRECT_OFFER = 1,
    DIRECT_READY,
    DIRECT_CLOSED,
    DIRECT_SENT,
};

static const u8 sText_WaitingForTrainer[] = _("Waiting for the other TRAINER.\nPress B to cancel.");
static const u8 sText_InvitationEnded[] = _("The invitation ended.");
static const u8 sText_DirectPartyUnavailable[] = _("Your party isn't ready for that.");
static u32 sLastRemoteSequence;
static struct NetplayPlayerState sLastPublishedState;
static struct NetplayPlayerState sRemotePlayers[NETPLAY_REMOTE_PLAYER_COUNT];

#define NETPLAY_BRIDGE_HEARTBEAT_TIMEOUT_FRAMES 120
#define NETPLAY_AVATAR_SPAWN_DELAY_FRAMES 60
static bool8 sNetplayBridgeHeartbeatSeen;
static bool8 sNetplayBridgeHeartbeatValue;
static bool8 sNetplayBridgeAlive;
static u16 sNetplayBridgeHeartbeatAge;
static u8 sNetplayAvatarSpawnDelay;
static bool8 sNetplayMapKnown;
static u8 sNetplayLastMapGroup;
static u8 sNetplayLastMapNum;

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

    /* The EWRAM linker segment is NOLOAD. Initialise the avatar slots here. */
    Overworld_ResetNetplayTrainerTracking();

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
    sNetplayBridgeHeartbeatSeen = FALSE;
    sNetplayBridgeHeartbeatValue = FALSE;
    sNetplayBridgeAlive = FALSE;
    sNetplayBridgeHeartbeatAge = 0;
    sNetplayAvatarSpawnDelay = NETPLAY_AVATAR_SPAWN_DELAY_FRAMES;
    sNetplayMapKnown = FALSE;
    sNetplayLastMapGroup = 0;
    sNetplayLastMapNum = 0;

    gNetplayLinkMailbox.magic = 0;
    gNetplayLinkMailbox.version = NETPLAY_LINK_MAILBOX_VERSION;
    gNetplayLinkMailbox.size = sizeof(struct NetplayLinkMailbox);
    gNetplayLinkMailbox.gameFlags = 0;
    gNetplayLinkMailbox.bridgeFlags = 0;
    gNetplayLinkMailbox.requestedLinkType = 0;
    gNetplayLinkMailbox.playerSlot = 0xFF;
    gNetplayLinkMailbox.playerCount = 0;
    gNetplayLinkMailbox.txWriteSequence = 0;
    gNetplayLinkMailbox.txReadSequence = 0;
    gNetplayLinkMailbox.rxWriteSequence = 0;
    gNetplayLinkMailbox.rxReadSequence = 0;
    gNetplayLinkMailbox.sessionGeneration = 0;
    memset((void *)gNetplayLinkMailbox.tx, 0, sizeof(gNetplayLinkMailbox.tx));
    memset((void *)gNetplayLinkMailbox.rx, 0, sizeof(gNetplayLinkMailbox.rx));

    sNetplayInitialized = TRUE;
    sNetplayBattleSave = FALSE;
    memset((void *)&gNetplayDirectMailbox, 0, sizeof(gNetplayDirectMailbox));
    gNetplayDirectMailbox.magic = NETPLAY_DIRECT_MAILBOX_MAGIC;
    sDirectActivity = 0;
    sDirectEventSequence = 0;
    sDirectWaitFrames = 0;

    /* Publish both signatures last so the desktop bridge never sees a half-init. */
    gNetplayLinkMailbox.magic = NETPLAY_LINK_MAILBOX_MAGIC;
    gNetplayMailbox.magic = NETPLAY_MAILBOX_MAGIC;
}

static void SendDirectCommand(u32 command, u32 argument)
{
    gNetplayDirectMailbox.argument = argument;
    gNetplayDirectMailbox.command = command;
    gNetplayDirectMailbox.commandSequence++;
}

static bool8 CanPlayDirect(u8 activity)
{
    u8 i;
    u8 usable = 0;
    u8 count = CalculatePlayerPartyCount();

    for (i = 0; i < count; i++)
        if (GetMonData(&gPlayerParty[i], MON_DATA_HP) != 0
         && !GetMonData(&gPlayerParty[i], MON_DATA_IS_EGG))
            usable++;

    return usable != 0 && (activity != NETPLAY_DIRECT_TRADE || count >= 2);
}

static void EndDirectWaiting(void)
{
    sDirectWaitFrames = 0;
    sDirectWaitingToken = 0;
    HideFieldMessageBox();
    UnlockPlayerFieldControls();
}

static void Task_ChooseDirectActivity(u8 taskId)
{
    u8 offer = gTasks[taskId].data[0];
    u8 activity;
    u8 result = gSpecialVar_Result;

    if (result == SCR_MENU_UNSET)
        return;
    DestroyTask(taskId);
    activity = offer ? offer : result + NETPLAY_DIRECT_BATTLE;
    if (!Netplay_LinkCanStart() || (offer ? result != 0 : result >= 2))
    {
        if (offer)
            SendDirectCommand(DIRECT_DECLINE, sDirectMenuArgument);
        UnlockPlayerFieldControls();
        return;
    }
    if (!CanPlayDirect(activity))
    {
        if (offer)
            SendDirectCommand(DIRECT_DECLINE, sDirectMenuArgument);
        UnlockPlayerFieldControls();
        ShowFieldAutoScrollMessage(sText_DirectPartyUnavailable);
        return;
    }

    sDirectWaitingToken = offer ? sDirectMenuArgument : 0;
    SendDirectCommand(offer ? DIRECT_ACCEPT : activity, sDirectMenuArgument);
    sDirectWaitFrames = 1800;
    ShowFieldAutoScrollMessage(sText_WaitingForTrainer);
}

bool8 Netplay_TryInteract(s16 x, s16 y, u8 elevation)
{
    u32 peer;

    if (!Netplay_LinkCanStart() || IsLinkOpen() || sDirectActivity || sDirectWaitFrames)
        return FALSE;
    peer = Overworld_GetNetplayTrainerAt(x, y, elevation);
    if (!peer || !ScriptMenu_Multichoice(18, 1, MULTICHOICE_NETPLAY_ACTIVITIES, FALSE))
        return FALSE;
    sDirectMenuArgument = peer;
    CreateTask(Task_ChooseDirectActivity, 90);
    return TRUE;
}

static bool8 IsDirectPeerNearby(u32 peer)
{
    s16 x, y;
    u8 elevation = PlayerGetElevation();

    PlayerGetDestCoords(&x, &y);
    return peer != 0
        && (Overworld_GetNetplayTrainerAt(x - 1, y, elevation) == peer
         || Overworld_GetNetplayTrainerAt(x + 1, y, elevation) == peer
         || Overworld_GetNetplayTrainerAt(x, y - 1, elevation) == peer
         || Overworld_GetNetplayTrainerAt(x, y + 1, elevation) == peer);
}

void Netplay_PollDirect(void)
{
    u32 sequence = gNetplayDirectMailbox.eventSequence;
    u32 event = gNetplayDirectMailbox.event;
    u32 token = gNetplayDirectMailbox.eventToken;
    u8 activity = gNetplayDirectMailbox.activity;
    u8 taskId;

    if ((!Netplay_LinkCanStart() || (event == DIRECT_CLOSED && token == sDirectMenuArgument))
     && FuncIsActiveTask(Task_ChooseDirectActivity))
        ScriptMenu_CloseNetplayChoice();

    if (sDirectWaitFrames && (!Netplay_LinkCanStart() || JOY_NEW(B_BUTTON) || --sDirectWaitFrames == 0))
    {
        if (Netplay_LinkCanStart())
            SendDirectCommand(DIRECT_CANCEL, sDirectWaitingToken);
        EndDirectWaiting();
    }

    if (sequence == sDirectEventSequence || sDirectActivity)
        return;
    if (event == DIRECT_OFFER)
    {
        if (ArePlayerFieldControlsLocked() || !Netplay_LinkCanStart() || IsLinkOpen()
         || !IsDirectPeerNearby(gNetplayDirectMailbox.peer))
            return;
        if (!CanPlayDirect(activity))
        {
            SendDirectCommand(DIRECT_DECLINE, token);
        }
        else if (ScriptMenu_Multichoice(16, 1, activity == NETPLAY_DIRECT_BATTLE
                                   ? MULTICHOICE_NETPLAY_BATTLE_OFFER : MULTICHOICE_NETPLAY_TRADE_OFFER, FALSE))
        {
            LockPlayerFieldControls();
            sDirectMenuArgument = token;
            taskId = CreateTask(Task_ChooseDirectActivity, 90);
            gTasks[taskId].data[0] = activity;
        }
    }
    else if (sDirectWaitFrames)
    {
        if (event == DIRECT_SENT && !sDirectWaitingToken)
            sDirectWaitingToken = token;
        else if (event == DIRECT_READY && (!sDirectWaitingToken || token == sDirectWaitingToken))
        {
            EndDirectWaiting();
            LockPlayerFieldControls();
            sDirectActivity = activity;
            gNetplayDirectMailbox.linkToken = token;
            CableClub_StartDirectActivity(activity == NETPLAY_DIRECT_TRADE);
        }
        else if (event == DIRECT_CLOSED && (!token || !sDirectWaitingToken || token == sDirectWaitingToken))
        {
            EndDirectWaiting();
            ShowFieldAutoScrollMessage(sText_InvitationEnded);
        }
    }
    sDirectEventSequence = sequence;
}

bool8 Netplay_IsDirectActivity(void)
{
    return sDirectActivity != 0;
}

void Netplay_ClearDirectActivity(void)
{
    sDirectActivity = 0;
    gNetplayDirectMailbox.linkToken = 0;
}

static void PublishLocalPlayerState(void)
{
    struct NetplayPlayerState state;
    struct NetplayPlayerState currentState;
    struct ObjectEvent *playerObject;
    u32 sequence;
    s16 x, y;
    s8 mapGroup, mapNum;

    memset(&state, 0, sizeof(state));
    if (IsLinkOpen() || gFieldLinkPlayerCount != 0)
    {
        state = sLastPublishedState;
        if (state.active)
            state.reserved = NETPLAY_PLAYER_STATE_READY | NETPLAY_PLAYER_STATE_LINK;
    }
    else if (gSaveBlock1Ptr != NULL && gPlayerAvatar.objectEventId < OBJECT_EVENTS_COUNT)
    {
        playerObject = &gObjectEvents[gPlayerAvatar.objectEventId];
        if (playerObject->active && playerObject->isPlayer && playerObject->spriteId < MAX_SPRITES
            && gSprites[playerObject->spriteId].inUse)
        {
            mapGroup = gSaveBlock1Ptr->location.mapGroup;
            mapNum = gSaveBlock1Ptr->location.mapNum;
            x = playerObject->currentCoords.x;
            y = playerObject->currentCoords.y;
            if (mapGroup >= 0 && mapNum >= 0 && x >= 0 && x <= 255 && y >= 0 && y <= 255)
            {
                state.active = TRUE;
                state.gender = gPlayerAvatar.gender;
                state.facing = playerObject->facingDirection;
                if (state.facing < DIR_SOUTH || state.facing > DIR_EAST)
                    state.facing = DIR_SOUTH;
                state.mapGroup = (u8)mapGroup;
                state.mapNum = (u8)mapNum;
                state.x = (u8)x;
                state.y = (u8)y;
                state.reserved = NETPLAY_PLAYER_STATE_READY;
                if (gPlayerAvatar.flags & PLAYER_AVATAR_FLAG_DASH)
                    state.reserved |= NETPLAY_PLAYER_STATE_RUNNING;
            }
        }
    }

    /* Compare against the mailbox as well as the cache. A save-state can
     * restore an old active local record before the current trainer sprite
     * has been recreated; publish inactive until the live sprite is ready. */
    CopyPlayerState(&gNetplayMailbox.local, &currentState);
    if (memcmp(&state, &sLastPublishedState, sizeof(state)) == 0
        && memcmp(&state, &currentState, sizeof(state)) == 0)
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

static void UpdateBridgeLiveness(void)
{
    u32 bridgeFlags = gNetplayLinkMailbox.bridgeFlags;
    bool8 heartbeatValue = (bridgeFlags & NETPLAY_LINK_BRIDGE_HEARTBEAT) != 0;

    if (!(bridgeFlags & NETPLAY_LINK_BRIDGE_CONNECTED))
    {
        sNetplayBridgeHeartbeatSeen = FALSE;
        sNetplayBridgeAlive = FALSE;
        sNetplayBridgeHeartbeatAge = 0;
        sNetplayAvatarSpawnDelay = NETPLAY_AVATAR_SPAWN_DELAY_FRAMES;
        return;
    }

    /* Do not trust a CONNECTED bit restored from an old emulator save-state.
     * Require a heartbeat transition from the live desktop bridge. */
    if (!sNetplayBridgeHeartbeatSeen)
    {
        sNetplayBridgeHeartbeatSeen = TRUE;
        sNetplayBridgeHeartbeatValue = heartbeatValue;
        sNetplayBridgeHeartbeatAge = 0;
        sNetplayBridgeAlive = FALSE;
        sNetplayAvatarSpawnDelay = NETPLAY_AVATAR_SPAWN_DELAY_FRAMES;
        return;
    }

    if (heartbeatValue != sNetplayBridgeHeartbeatValue)
    {
        sNetplayBridgeHeartbeatValue = heartbeatValue;
        sNetplayBridgeHeartbeatAge = 0;
        if (!sNetplayBridgeAlive)
        {
            sNetplayBridgeAlive = TRUE;
            sNetplayAvatarSpawnDelay = NETPLAY_AVATAR_SPAWN_DELAY_FRAMES;
        }
    }
    else if (sNetplayBridgeHeartbeatAge < NETPLAY_BRIDGE_HEARTBEAT_TIMEOUT_FRAMES)
    {
        sNetplayBridgeHeartbeatAge++;
    }

    if (sNetplayBridgeHeartbeatAge >= NETPLAY_BRIDGE_HEARTBEAT_TIMEOUT_FRAMES)
    {
        sNetplayBridgeAlive = FALSE;
        sNetplayAvatarSpawnDelay = NETPLAY_AVATAR_SPAWN_DELAY_FRAMES;
    }
}

static void UpdateRemotePlayerSprites(void)
{
    u8 i;
    u8 localMapGroup, localMapNum;

    if (IsLinkOpen() || gFieldLinkPlayerCount != 0
        || !sNetplayBridgeAlive || sNetplayAvatarSpawnDelay != 0
        || gSaveBlock1Ptr == NULL
        || gPlayerAvatar.objectEventId >= OBJECT_EVENTS_COUNT
        || !gObjectEvents[gPlayerAvatar.objectEventId].active
        || gObjectEvents[gPlayerAvatar.objectEventId].spriteId >= MAX_SPRITES)
    {
        for (i = 0; i < NETPLAY_REMOTE_PLAYER_COUNT; i++)
            Overworld_RemoveNetplayTrainer(i);
        return;
    }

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

        Overworld_UpdateNetplayTrainer(i, remote->x, remote->y, remote->gender, remote->facing,
                                       remote->reserved, remote->playerIdHash);
    }
}

bool8 Netplay_LinkCanStart(void)
{
    return gNetplayLinkMailbox.magic == NETPLAY_LINK_MAILBOX_MAGIC
        && gNetplayLinkMailbox.version == NETPLAY_LINK_MAILBOX_VERSION
        && sNetplayBridgeAlive
        && (gNetplayLinkMailbox.bridgeFlags & NETPLAY_LINK_BRIDGE_CONNECTED);
}

bool8 Netplay_LinkBegin(u16 linkType)
{
    sNetplayBattleSave = FALSE;
    if (!Netplay_LinkCanStart())
        return FALSE;

    /* Leave unsupported link activities on the original hardware serial path. */
    switch (linkType)
    {
    case LINKTYPE_TRADE:
    case LINKTYPE_TRADE_CONNECTING:
    case LINKTYPE_TRADE_SETUP:
    case LINKTYPE_TRADE_DISCONNECTED:
    case LINKTYPE_BATTLE:
    case LINKTYPE_SINGLE_BATTLE:
    case LINKTYPE_DOUBLE_BATTLE:
    case LINKTYPE_MULTI_BATTLE:
        break;
    default:
        return FALSE;
    }

    gNetplayLinkMailbox.requestedLinkType = linkType;
    gNetplayLinkMailbox.playerSlot = 0xFF;
    gNetplayLinkMailbox.playerCount = 0;
    gNetplayLinkMailbox.txWriteSequence = 0;
    gNetplayLinkMailbox.txReadSequence = 0;
    gNetplayLinkMailbox.rxWriteSequence = 0;
    gNetplayLinkMailbox.rxReadSequence = 0;
    gNetplayLinkMailbox.sessionGeneration++;
    if (gNetplayLinkMailbox.sessionGeneration == 0)
        gNetplayLinkMailbox.sessionGeneration = 1;
    gNetplayLinkMailbox.gameFlags = NETPLAY_LINK_GAME_JOIN_REQUESTED;
    sNetplayBattleSave = linkType == LINKTYPE_BATTLE;
    return TRUE;
}

void Netplay_LinkEnd(void)
{
    gNetplayLinkMailbox.gameFlags = 0;
    gNetplayLinkMailbox.requestedLinkType = 0;
    gNetplayLinkMailbox.playerSlot = 0xFF;
    gNetplayLinkMailbox.playerCount = 0;
    gNetplayLinkMailbox.txWriteSequence = 0;
    gNetplayLinkMailbox.txReadSequence = 0;
    gNetplayLinkMailbox.rxWriteSequence = 0;
    gNetplayLinkMailbox.rxReadSequence = 0;
}

void Netplay_LinkSetSaving(bool8 saving)
{
    if (!(gNetplayLinkMailbox.gameFlags & NETPLAY_LINK_GAME_JOIN_REQUESTED))
        return;

    if (saving)
        gNetplayLinkMailbox.gameFlags |= NETPLAY_LINK_GAME_SAVING;
    else
        gNetplayLinkMailbox.gameFlags &= ~NETPLAY_LINK_GAME_SAVING;
}

bool8 Netplay_TakeBattleSaveMode(void)
{
    bool8 fullSave = sNetplayBattleSave;
    sNetplayBattleSave = FALSE;
    return fullSave;
}

bool8 Netplay_LinkHasFailed(void)
{
    return !sNetplayBridgeAlive || (gNetplayLinkMailbox.bridgeFlags & NETPLAY_LINK_BRIDGE_SESSION_FAILED);
}

bool8 Netplay_LinkGetSession(u8 *localId, u8 *playerCount)
{
    UpdateBridgeLiveness();
    if (Netplay_LinkHasFailed()
        || gNetplayLinkMailbox.magic != NETPLAY_LINK_MAILBOX_MAGIC
        || gNetplayLinkMailbox.version != NETPLAY_LINK_MAILBOX_VERSION
        || !(gNetplayLinkMailbox.bridgeFlags & NETPLAY_LINK_BRIDGE_SESSION_READY))
        return FALSE;

    if (gNetplayLinkMailbox.playerCount < 2 || gNetplayLinkMailbox.playerCount > 4
        || gNetplayLinkMailbox.playerSlot >= gNetplayLinkMailbox.playerCount)
        return FALSE;

    *localId = gNetplayLinkMailbox.playerSlot;
    *playerCount = gNetplayLinkMailbox.playerCount;
    return TRUE;
}

bool8 Netplay_LinkPushFrame(const u16 *words)
{
    u32 writeSequence = gNetplayLinkMailbox.txWriteSequence;
    u32 readSequence = gNetplayLinkMailbox.txReadSequence;
    struct NetplayLinkTxPacket *packet;

    if (!(gNetplayLinkMailbox.bridgeFlags & NETPLAY_LINK_BRIDGE_SESSION_READY)
        || writeSequence - readSequence >= NETPLAY_LINK_QUEUE_CAPACITY)
        return FALSE;

    packet = (struct NetplayLinkTxPacket *)&gNetplayLinkMailbox.tx[writeSequence % NETPLAY_LINK_QUEUE_CAPACITY];
    memcpy(packet->words, words, sizeof(packet->words));
    /* Publish the packet only after its contents have been copied. */
    gNetplayLinkMailbox.txWriteSequence = writeSequence + 1;
    return TRUE;
}

bool8 Netplay_LinkPopFrame(struct NetplayLinkRxPacket *frame)
{
    u32 readSequence = gNetplayLinkMailbox.rxReadSequence;
    u32 writeSequence = gNetplayLinkMailbox.rxWriteSequence;
    volatile const struct NetplayLinkRxPacket *packet;

    if (readSequence == writeSequence || writeSequence - readSequence > NETPLAY_LINK_QUEUE_CAPACITY)
        return FALSE;

    packet = &gNetplayLinkMailbox.rx[readSequence % NETPLAY_LINK_QUEUE_CAPACITY];
    memcpy(frame->words, (const void *)packet->words, sizeof(frame->words));
    gNetplayLinkMailbox.rxReadSequence = readSequence + 1;
    return TRUE;
}

u32 Netplay_LinkGetTxPending(void)
{
    return gNetplayLinkMailbox.txWriteSequence - gNetplayLinkMailbox.txReadSequence;
}

u32 Netplay_LinkGetRxPending(void)
{
    return gNetplayLinkMailbox.rxWriteSequence - gNetplayLinkMailbox.rxReadSequence;
}

void Netplay_Update(void)
{
    if (!sNetplayInitialized || gNetplayMailbox.magic != NETPLAY_MAILBOX_MAGIC
        || gNetplayMailbox.version != NETPLAY_MAILBOX_VERSION
        || gNetplayLinkMailbox.magic != NETPLAY_LINK_MAILBOX_MAGIC
        || gNetplayLinkMailbox.version != NETPLAY_LINK_MAILBOX_VERSION)
        Netplay_Init();

    if (!(gNetplayLinkMailbox.gameFlags & NETPLAY_LINK_GAME_JOIN_REQUESTED))
        UpdateBridgeLiveness();
    if (sNetplayBridgeAlive && sNetplayAvatarSpawnDelay > 0)
        sNetplayAvatarSpawnDelay--;

    if (gSaveBlock1Ptr != NULL)
    {
        u8 mapGroup = (u8)gSaveBlock1Ptr->location.mapGroup;
        u8 mapNum = (u8)gSaveBlock1Ptr->location.mapNum;
        if (!sNetplayMapKnown || mapGroup != sNetplayLastMapGroup || mapNum != sNetplayLastMapNum)
        {
            sNetplayMapKnown = TRUE;
            sNetplayLastMapGroup = mapGroup;
            sNetplayLastMapNum = mapNum;
            if (sNetplayBridgeAlive)
                sNetplayAvatarSpawnDelay = NETPLAY_AVATAR_SPAWN_DELAY_FRAMES;
        }
    }

    PublishLocalPlayerState();
    ReadRemotePlayerStates();
    UpdateRemotePlayerSprites();
}
