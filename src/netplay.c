#include "global.h"
#include "gflib.h"
#include "battle.h"
#include "characters.h"
#include "data.h"
#include "event_object_lock.h"
#include "graphics.h"
#include "new_menu_helpers.h"
#include "menu.h"
#include "pokemon_icon.h"
#include "constants/moves.h"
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
EWRAM_DATA volatile struct NetplayRoster gNetplayRoster;
typedef char NetplayRosterSizeMustBe420Bytes[(sizeof(struct NetplayRoster) == 420) ? 1 : -1];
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
static EWRAM_DATA struct NetplayPlayerState sRemotePlayers[NETPLAY_REMOTE_PLAYER_COUNT];
static EWRAM_DATA struct NetplayLabel sLabels[NETPLAY_REMOTE_PLAYER_COUNT];
static EWRAM_DATA struct NetplayBattleView sRemoteBattle;
static u32 sWatchedPlayer;
static u16 sViewRevision;
static u8 sOnline;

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

    /* The EWRAM linker segment is NOLOAD. Initialise the avatar slots here. */
    Overworld_ResetNetplayTrainerTracking();

    gNetplayMailbox.magic = 0;
    gNetplayMailbox.version = NETPLAY_MAILBOX_VERSION;
    gNetplayMailbox.size = sizeof(struct NetplayMailbox);
    gNetplayMailbox.localSequence = 0;
    gNetplayMailbox.remoteSequence = 0;
    memset((void *)&gNetplayMailbox.local, 0, sizeof(gNetplayMailbox.local));
    memset((void *)gNetplayMailbox.remote, 0, sizeof(gNetplayMailbox.remote));
    memset((void *)&gNetplayRoster, 0, sizeof(gNetplayRoster));
    gNetplayRoster.version = 1;
    gNetplayRoster.size = sizeof(gNetplayRoster);
    memset(sRemotePlayers, 0, sizeof(sRemotePlayers));
    memset(sLabels, 0, sizeof(sLabels));
    sWatchedPlayer = 0;
    sOnline = 0;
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

    gNetplayRoster.magic = NETPLAY_ROSTER_MAGIC;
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
    struct NetplayLabel labels[NETPLAY_REMOTE_PLAYER_COUNT];
    struct NetplayBattleView view;
    u32 watched;
    u8 online;
    u32 sequenceBefore, sequenceAfter;
    u8 i;

    sequenceBefore = gNetplayMailbox.remoteSequence;
    if ((sequenceBefore & 1) || sequenceBefore == sLastRemoteSequence)
        return;

    online = gNetplayRoster.online;
    watched = gNetplayRoster.watchedPlayer;
    view = gNetplayRoster.remoteBattle;
    for (i = 0; i < NETPLAY_REMOTE_PLAYER_COUNT; i++)
    {
        labels[i] = gNetplayRoster.labels[i];
        if (i < NETPLAY_LEGACY_SLOTS)
            CopyPlayerState(&gNetplayMailbox.remote[i], &snapshot[i]);
        else
            CopyPlayerState(&gNetplayRoster.extra[i - NETPLAY_LEGACY_SLOTS], &snapshot[i]);
    }

    sequenceAfter = gNetplayMailbox.remoteSequence;
    if (sequenceBefore != sequenceAfter || (sequenceAfter & 1))
        return;

    if (sWatchedPlayer != watched || memcmp(&sRemoteBattle, &view, sizeof(view)) != 0)
    {
        sViewRevision++;
        sWatchedPlayer = watched;
        sRemoteBattle = view;
    }
    sOnline = online <= NETPLAY_REMOTE_PLAYER_COUNT + 1 ? online : 0;
    memcpy(sRemotePlayers, snapshot, sizeof(snapshot));
    memcpy(sLabels, labels, sizeof(labels));
    sLastRemoteSequence = sequenceAfter;
}

const struct NetplayLabel *Netplay_GetLabel(u8 slot)
{
    return &sLabels[slot];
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
        Overworld_ResetNetplayTrainerTracking();
        return;
    }

    Overworld_SetNetplayCount(sOnline);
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
    if (gNetplayLinkMailbox.requestedLinkType == LINKTYPE_BATTLE)
        gNetplayRoster.localBattle.count = 0;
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

    gNetplayRoster.localBattle.count = 0;
    PublishLocalPlayerState();
    ReadRemotePlayerStates();
    UpdateRemotePlayerSprites();
}

// Public battle information only. No selected commands, party buffers,
// held items, save data or RNG state ever enter the spectator channel.
void Netplay_PublishBattle(void)
{
    struct NetplayBattleView view = {0};
    u8 i;

    if (!sNetplayInitialized || !gNetplayMailbox.local.active
     || (gBattlersCount != 2 && gBattlersCount != 4)
     || (gBattleTypeFlags & (BATTLE_TYPE_SAFARI | BATTLE_TYPE_OLD_MAN_TUTORIAL | BATTLE_TYPE_POKEDUDE)))
        return;

    view.turn = gBattleResults.battleTurnCounter < 255 ? gBattleResults.battleTurnCounter + 1 : 255;
    view.outcome = gBattleOutcome;
    for (i = 0; i < gBattlersCount; i++)
    {
        const struct BattlePokemon *mon = &gBattleMons[i];
        struct NetplayBattler *shown;
        if (gBattlerPositions[i] >= gBattlersCount || (gAbsentBattlerFlags & (1 << i))
         || !mon->maxHP || !mon->species || mon->species >= SPECIES_EGG)
            continue;
        shown = &view.mons[gBattlerPositions[i]];
        shown->species = mon->species;
        shown->level = mon->level;
        shown->hpPercent = (mon->hp * 100 + mon->maxHP - 1) / mon->maxHP;
        if (gLastMoves[i] < MOVES_COUNT)
            shown->move = gLastMoves[i];
    }
    view.count = gBattlersCount;
    gNetplayRoster.localBattle = view;
}

#define WATCH_WIDTH 26
static const struct WindowTemplate sWatchWindow = {
    .bg = 0, .tilemapLeft = 2, .tilemapTop = 2, .width = WATCH_WIDTH, .height = 15,
    .paletteNum = 15, .baseBlock = 8,
};
static const u8 sWatchNone[] = _("No live battles right now.");
static const u8 sWatchLoading[] = _("Joining battle...");
static const u8 sWatchLive[] = _("LIVE");
static const u8 sWatchVs[] = _("vs");
static const u8 sWatchTurn[] = _("TURN");
static const u8 sWatchLevel[] = _("Lv");
static const u8 sWatchFainted[] = _("Fainted");
static const u8 sWatchEnd[] = _("FINISHED");
static const u8 sWatchHelp[] = _("LEFT/RIGHT  Switch      B  Close");

static void WatchText(u8 window, const u8 *text, u8 x, u8 y, u8 ink)
{
    u8 colours[] = {1, ink, 3};
    AddTextPrinterParameterized3(window, FONT_SMALL, x, y, colours, TEXT_SKIP_DRAW, text);
}

static u8 WatchChar(u8 c)
{
    if (c >= 'A' && c <= 'Z') return CHAR_A + c - 'A';
    if (c >= 'a' && c <= 'z') return CHAR_a + c - 'a';
    if (c >= '0' && c <= '9') return CHAR_0 + c - '0';
    if (c == '-') return CHAR_HYPHEN;
    if (c == '_') return CHAR_UNDERSCORE;
    return CHAR_SPACE;
}

// Render the game's own party icons in the text window. Mapping to the menu
// palette avoids claiming four OBJ palettes or replacing any field sprites.
static void WatchIcon(u8 window, u16 species, u8 top, u8 size)
{
    const u8 *source = GetMonIconPtr(species, 0, FALSE);
    const u16 *palette = GetValidMonIconPalettePtr(species);
    u8 *tiles = (u8 *)GetWindowAttribute(window, WINDOW_TILE_DATA);
    u8 lookup[16], i, j, x, y;
    for (i = 1; i < 16; i++)
    {
        u16 best = 0xFFFF;
        for (j = 1; j <= 10; j++)
        {
            s16 dr = (palette[i] & 31) - (gStandardMenuPalette[j] & 31);
            s16 dg = ((palette[i] >> 5) & 31) - ((gStandardMenuPalette[j] >> 5) & 31);
            s16 db = (palette[i] >> 10) - (gStandardMenuPalette[j] >> 10);
            u16 delta = dr * dr + dg * dg + db * db;
            if (delta < best)
            {
                best = delta;
                lookup[i] = j;
            }
        }
    }
    for (y = 0; y < size; y++)
    {
        u8 sy = size == 32 ? y : 2 * y;
        for (x = 0; x < size; x++)
        {
            u8 sx = size == 32 ? x : 2 * x;
            u8 dx = x + (32 - size) / 2;
            u8 dy = y + top;
            u8 c = source[(sy / 8 * 4 + sx / 8) * 32 + sy % 8 * 4 + sx % 8 / 2];
            c = (c >> (4 * (sx % 2))) & 15;
            if (c)
            {
                u8 *dest = &tiles[(dy / 8 * WATCH_WIDTH + dx / 8) * 32 + dy % 8 * 4 + dx % 8 / 2];
                u8 shift = dx % 2 * 4;
                *dest = (*dest & ~(15 << shift)) | (lookup[c] << shift);
            }
        }
    }
}

static void DrawWatch(u8 window, u8 slot)
{
    const struct NetplayBattleView *view = &sRemoteBattle;
    u8 text[12];
    u8 i;
    FillWindowPixelBuffer(window, PIXEL_FILL(1));
    WatchText(window, sWatchHelp, 16, 104, 2);
    if (slot >= NETPLAY_REMOTE_PLAYER_COUNT)
    {
        WatchText(window, sWatchNone, 32, 46, 2);
    }
    else
    {
        WatchText(window, sWatchLive, 4, 0, 6);
        for (i = 0; i < 7 && sLabels[slot].name[i]; i++)
            text[i] = WatchChar(sLabels[slot].name[i]);
        text[i] = EOS;
        WatchText(window, text, 30, 0, 8);
        if (sWatchedPlayer != gNetplayRoster.focus || (view->count != 2 && view->count != 4))
        {
            WatchText(window, sWatchLoading, 48, 46, 2);
        }
        else
        {
            bool8 doubles = view->count == 4;
            if (view->opponentColour)
            {
                u8 other;
                for (other = 0; other < NETPLAY_REMOTE_PLAYER_COUNT; other++)
                {
                    if (!sRemotePlayers[other].active || (sLabels[other].colour & 127) + 1 != view->opponentColour)
                        continue;
                    WatchText(window, sWatchVs, 78, 0, 2);
                    for (i = 0; i < 7 && sLabels[other].name[i]; i++)
                        text[i] = WatchChar(sLabels[other].name[i]);
                    text[i] = EOS;
                    WatchText(window, text, 92, 0, 4);
                    break;
                }
            }
            if (view->outcome)
                WatchText(window, sWatchEnd, 136, 0, 2);
            else
            {
                WatchText(window, sWatchTurn, 142, 0, 2);
                ConvertIntToDecimalStringN(text, view->turn, STR_CONV_MODE_LEFT_ALIGN, 3);
                WatchText(window, text, 176, 0, 2);
            }
            for (i = 0; i < view->count; i++)
            {
                u8 index = doubles ? (i % 2) * 2 + i / 2 : i;
                const struct NetplayBattler *mon = &view->mons[index];
                u8 y = 18 + i * (doubles ? 21 : 42);
                u8 hp = mon->hpPercent > 100 ? 100 : mon->hpPercent;
                u8 ink = hp > 50 ? 6 : hp > 20 ? 5 : 4;
                u8 *end;
                if (mon->species == SPECIES_NONE || mon->species >= SPECIES_EGG)
                    continue;
                WatchIcon(window, mon->species, y, doubles ? 16 : 32);
                WatchText(window, gSpeciesNames[mon->species], 33, y, (index & 1) ? 4 : 8);
                WatchText(window, sWatchLevel, 102, y, 2);
                ConvertIntToDecimalStringN(text, mon->level, STR_CONV_MODE_LEFT_ALIGN, 3);
                WatchText(window, text, 116, y, 2);
                end = ConvertIntToDecimalStringN(text, hp, STR_CONV_MODE_LEFT_ALIGN, 3);
                *end++ = CHAR_PERCENT;
                *end = EOS;
                WatchText(window, text, 174, y, 2);
                FillWindowPixelRect(window, PIXEL_FILL(3), 34, y + 14, 166, 3);
                if (hp)
                    FillWindowPixelRect(window, PIXEL_FILL(ink), 34, y + 14, (hp * 166 + 99) / 100, 3);
                if (!doubles && !hp)
                    WatchText(window, sWatchFainted, 34, y + 18, 4);
                else if (!doubles && mon->move && mon->move < MOVES_COUNT)
                    WatchText(window, gMoveNames[mon->move], 34, y + 18, 2);
            }
        }
    }
    CopyWindowToVram(window, COPYWIN_FULL);
}

static void Task_Watch(u8 taskId)
{
    s16 *data = gTasks[taskId].data;
    u8 slot = data[1];
    s16 direction = JOY_NEW(DPAD_LEFT) ? -1 : 1;
    bool8 change = JOY_NEW(DPAD_LEFT | DPAD_RIGHT) != 0;
    u8 i;

    if (!Netplay_LinkCanStart() || JOY_NEW(B_BUTTON | START_BUTTON))
    {
        gNetplayRoster.focus = 0;
        ClearStdWindowAndFrame(data[0], TRUE);
        RemoveWindow(data[0]);
        ClearPlayerHeldMovementAndUnfreezeObjectEvents();
        UnlockPlayerFieldControls();
        DestroyTask(taskId);
        return;
    }
    if (change || slot >= NETPLAY_REMOTE_PLAYER_COUNT
     || !(sLabels[slot].colour & NETPLAY_WATCHABLE)
     || sRemotePlayers[slot].playerIdHash != gNetplayRoster.focus)
    {
        if (slot >= NETPLAY_REMOTE_PLAYER_COUNT)
            slot = direction > 0 ? NETPLAY_REMOTE_PLAYER_COUNT - 1 : 0;
        for (i = 0; i < NETPLAY_REMOTE_PLAYER_COUNT; i++)
        {
            slot = (slot + direction + NETPLAY_REMOTE_PLAYER_COUNT) % NETPLAY_REMOTE_PLAYER_COUNT;
            if (sRemotePlayers[slot].active && (sLabels[slot].colour & NETPLAY_WATCHABLE))
                break;
        }
        if (i == NETPLAY_REMOTE_PLAYER_COUNT)
            slot = NETPLAY_REMOTE_PLAYER_COUNT;
        gNetplayRoster.focus = slot < NETPLAY_REMOTE_PLAYER_COUNT ? sRemotePlayers[slot].playerIdHash : 0;
    }
    if (data[1] != slot || data[2] != (s16)sViewRevision)
    {
        data[1] = slot;
        data[2] = sViewRevision;
        DrawWatch(data[0], slot);
    }
}

void Netplay_OpenWatch(void)
{
    u8 window = AddWindow(&sWatchWindow);
    u8 task;
    if (window == WINDOW_NONE)
    {
        ClearPlayerHeldMovementAndUnfreezeObjectEvents();
        UnlockPlayerFieldControls();
        return;
    }
    PutWindowTilemap(window);
    DrawStdWindowFrame(window, FALSE);
    task = CreateTask(Task_Watch, 80);
    gTasks[task].data[0] = window;
    gTasks[task].data[1] = -1;
}

bool8 Netplay_IsWatching(void)
{
    return FuncIsActiveTask(Task_Watch);
}
