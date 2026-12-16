// Host fixture. Include the game code to exercise its static callbacks.
// Only the callbacks under test and their dependencies are linked.
#include <assert.h>
#include "src/link.c"
#include "src/netplay.c"
#include "src/battle_controllers.c"
#include "src/battle_script_commands.c"

struct Main gMain;
struct Task gTasks[NUM_TASKS];
u32 gBattleTypeFlags, gBattleControllerExecFlags;
u16 gPauseCounterBattle, gSpecialVar_ItemId, gHeldKeyCodeToSend;
u8 gLinkTransferringData;
u8 gBattleCommunication[BATTLE_COMMUNICATION_ENTRIES_COUNT];
const u8 *gBattlescriptCurrInstr;
u8 gActiveBattler, gBattlerAttacker, gBattlerTarget, gAbsentBattlerFlags, gEffectBattler;
u8 *gLinkBattleSendBuffer;
u8 Rfu_GetMultiplayerId(void) { assert(0); }
bool32 Rfu_InitBlockSend(const u8 *src, size_t size) { assert(0); }
bool8 Rfu_IsMaster(void) { assert(0); }
bool8 IsLinkRfuTaskFinished(void) { assert(0); }

static int CountWait(void (*command)(void), u16 frames, bool8 shown)
{
    const u8 script[] = {0, frames & 255, frames >> 8};
    int ticks = 0;

    gBattleCommunication[MSG_DISPLAY] = shown;
    gBattlescriptCurrInstr = script;
    gBattleControllerExecFlags = 1;
    for (int i = 0; i < 100; i++)
        command();
    assert(gPauseCounterBattle == 0 && gBattlescriptCurrInstr == script);

    gBattleControllerExecFlags = 0;
    while (gBattlescriptCurrInstr == script && ++ticks < 300)
        command();
    assert(gBattlescriptCurrInstr == script + 3 && gPauseCounterBattle == 0);
    return ticks;
}

static int SendBlocks(void)
{
    u8 queue[BATTLE_BUFFER_LINK_SIZE] = {0}, bytes[256];
    const int lengths[] = {1, 4, 9, 40, 100, 1, 4, 1};
    int blocks = 0, pos = 0, remaining = 0, ticks = 0;

    gLinkBattleSendBuffer = queue;
    memset(gTasks, 0, sizeof(gTasks));
    gTasks[0].data[11] = 3; // Link established, controller queue ready.
    for (int i = 0; i < sizeof(bytes); i++)
        bytes[i] = i + 1;
    for (int i = 0; i < ARRAY_COUNT(lengths); i++)
        PrepareBufferDataTransferLink(BUFFER_A, lengths[i], bytes);

    while (gTasks[0].data[14] != gTasks[0].data[15])
    {
        assert(++ticks <= 500);
        if (gSendCmd[0] == LINKCMD_INIT_BLOCK)
        {
            assert(remaining == 0 && blocks < ARRAY_COUNT(lengths));
            remaining = gSendCmd[1];
            assert(remaining == LINK_BUFF_DATA + (lengths[blocks] / 4 + 1) * 4);
        }
        else if (gSendCmd[0] == LINKCMD_CONT_BLOCK)
        {
            assert(remaining > 0);
            for (int j = 0; j < 14 && remaining; ++j, ++pos, --remaining)
                assert(((u8 *)&gSendCmd[1])[j] == queue[pos]);
            if (!remaining)
                blocks++;
        }
        else
            assert(gSendCmd[0] == 0);
        memset(gSendCmd, 0, sizeof(gSendCmd));
        if (gLinkCallback)
            gLinkCallback();
        Task_HandleSendLinkBuffersData(0);
    }
    assert(blocks == ARRAY_COUNT(lengths) && !remaining && pos == gTasks[0].data[14]);
    gLinkBattleSendBuffer = NULL;
    return ticks;
}

static void TestBackpressure(void)
{
    u8 advance = 0;
    volatile struct NetplayLinkMailbox *m = &gNetplayLinkMailbox;
    m->magic = NETPLAY_LINK_MAILBOX_MAGIC;
    m->version = NETPLAY_LINK_MAILBOX_VERSION;
    m->bridgeFlags = NETPLAY_LINK_BRIDGE_CONNECTED | NETPLAY_LINK_BRIDGE_SESSION_READY;
    m->playerCount = 2;
    sNetplayBridgeAlive = sNetplayBridgeHeartbeatSeen = TRUE;
    gLink.state = LINK_STATE_CONN_ESTABLISHED;

    // A slow bridge still delivers incoming commands while idles are skipped.
    for (int i = 0; i < 10; i++)
        NetplayLinkMain1(&advance, gSendCmd, gRecvCmds);
    assert(m->txWriteSequence == 2);
    m->rx[0].words[1][0] = LINKCMD_INIT_BLOCK;
    m->rxWriteSequence = 1;
    NetplayLinkMain1(&advance, gSendCmd, gRecvCmds);
    assert(m->rxReadSequence == 1 && gRecvCmds[1][0] == LINKCMD_INIT_BLOCK);
    for (int i = 2; i < NETPLAY_LINK_QUEUE_CAPACITY; i++)
    {
        gSendCmd[0] = LINKCMD_CONT_BLOCK;
        gSendCmd[1] = i;
        NetplayLinkMain1(&advance, gSendCmd, gRecvCmds);
        assert(!sNetplaySendStalled && m->tx[i].words[1] == i);
    }
    gSendCmd[1] = 123;
    NetplayLinkMain1(&advance, gSendCmd, gRecvCmds);
    assert(sNetplaySendStalled && m->txWriteSequence == NETPLAY_LINK_QUEUE_CAPACITY);
    m->txReadSequence++;
    NetplayLinkMain1(&advance, gSendCmd, gRecvCmds);
    assert(!sNetplaySendStalled && m->tx[0].words[1] == 123);
}

int main(void)
{
    sNetplayLinkMode = TRUE;
    gReceivedRemoteLinkPlayers = TRUE;
    gBattleTypeFlags = BATTLE_TYPE_LINK | BATTLE_TYPE_LINK_IN_BATTLE;
    gNetplayLinkMailbox.requestedLinkType = LINKTYPE_TRADE;
    assert(SendBlocks() == 96);
    gNetplayLinkMailbox.requestedLinkType = LINKTYPE_SINGLE_BATTLE;
    assert(SendBlocks() == 96);
    gNetplayLinkMailbox.requestedLinkType = LINKTYPE_BATTLE;
    assert(SendBlocks() == 37);
    assert(CountWait(Cmd_waitmessage, 64, TRUE) == 32);
    assert(CountWait(Cmd_waitmessage, 1, TRUE) == 1);
    assert(CountWait(Cmd_waitmessage, 64, FALSE) == 1);
    assert(CountWait(Cmd_pause, 32, TRUE) == 12);
    assert(CountWait(Cmd_pause, 5, TRUE) == 5);
    TestBackpressure();
    gBattleTypeFlags = BATTLE_TYPE_LINK;
    assert(CountWait(Cmd_waitmessage, 64, TRUE) == 64);
    sNetplayLinkMode = FALSE;
    gBattleTypeFlags |= BATTLE_TYPE_LINK_IN_BATTLE;
    assert(CountWait(Cmd_pause, 32, TRUE) == 32);
    assert(CountWait(Cmd_waitmessage, 64, TRUE) == 64);
    return 0;
}
