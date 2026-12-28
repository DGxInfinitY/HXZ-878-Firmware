"""dmrmodem: raw DMR bursts (data, CSBK, headers) between the baseband and the host over the USB debug
channel; the host does everything above the burst. Host side: tools/dmrmodem.py."""
import struct

NAME = "dmrmodem"
VERSION = 3                                # tools/dmrmodem.py checks it: the RAM layout is shared
RING = 256
RAM = 32 + RING
SOURCES = ["dmrmodem.c"]
HOOKS = [
    dict(site=0x08085A3A, orig="0bf0c3f9", asm="bl {dm_rx_store}",
         why="sct_rx_field_dispatch -> sct_data_frame_store: copy every received burst for the host"),
    dict(site=0x08088870, orig="09f0a3fb", asm="bl {dm_tx_start}",
         why="sct_dmr_data_start -> dmr_data_tx_start: first burst from the host's ring"),
    dict(site=0x0808AA66, orig="03f071fa", asm="bl {dm_tx_next}",
         why="sct_dmr_tx_next -> sct_tx_queue_step: next burst from the host's ring"),
    dict(site=0x08068350, orig="fef772fb", asm="bl {dm_sent}",
         why="dmr_rx_event_sm, data call over -> evt_enqueue(0x59): no 'sent' popup for our calls"),
    dict(site=0x08068366, orig="fef767fb", asm="bl {dm_sent}", why="same, evt_enqueue(0x5B)"),
]


def test(e, m, fw):
    S, now = m["ram"], 1000
    u32 = lambda o: e.r32(S + o)
    log = []
    e.stub(fw["sct_data_frame_store"], lambda e: log.append("store"))
    e.stub(fw["sct_tx_queue_step"], lambda e: log.append("stockstep"))
    e.stub(fw["dmr_data_tx_start"], lambda e: log.append("stockstart"))
    for n in ("dmr_tx_slot_setup", "dmr_rx_quiesce", "dmr_bb_wait_idle"):
        e.stub(fw[n], lambda e: None)
    e.stub(fw["sct_set_work_mode"], lambda e: log.append(("mode", e.read(e.arg(0), 3))))
    e.stub(fw["sct_status_publish"], lambda e: log.append(("publish", e.arg(0) == fw["dmr_link_state"], e.r8(fw["dmr_tx_bursts"]))))
    e.stub(fw["sct_set_digc_data_frame"], lambda e: log.append(("tx", bytes(e.read(e.arg(0), 2 + e.r8(e.arg(0) + 1))))))
    e.stub(fw["sct_op_dispatch"], lambda e: log.append(("op", e.arg(0), e.arg(1), bytes(e.read(e.arg(3), 4 if e.arg(1) == 4 else 1)))))
    e.stub(fw["dmr_bb_cmd_enqueue"], lambda e: log.append(("cmd", e.arg(0), e.arg(1), e.arg(2))))
    e.stub(fw["evt_enqueue"], lambda e: log.append(("evt", e.arg(0))))
    e.stub(fw["chan_is_digital"], lambda e: 1)
    f = m["syms"]

    def go(fn, *a):
        log.clear()
        r = e.call(f[fn], *a)
        return r, list(log)

    def burst(prop, data):
        e.write(fw["sct_data_latched"], bytes([prop, len(data)]) + data + bytes(27 - len(data)))
        e.w32(fw["sct_evt_mask"], 0x440)

    def stock(why):
        burst(7, bytes(12))
        assert go("dm_rx_store")[1] == ["store"], why
        assert go("dm_tx_start")[1] == ["stockstart"], why
        assert go("dm_tx_next")[1] == ["stockstep"], why
        assert go("dm_sent", 0x5B)[1] == [("evt", 0x5B)], why
        assert go("dm_key", S, 0)[0] == 1, why

    e.w32(fw["OSTime"], now)
    e.w8(fw["rf_tx_active"], 0)
    e.write(S, b"\xA5" * RAM); stock("garbage RAM")
    e.write(S, bytes(RAM)); stock("cleared RAM")
    e.w32(S, 0x314D4D44); stock("no lease")
    e.w32(S + 4, now); stock("lease expired")
    e.w32(S + 4, now + 5000); stock("lease from before a reboot")
    assert u32(8) == 0

    def ring(off, n):
        return bytes(e.r8(S + 32 + (off + i) % RING) for i in range(n))

    def put(off, b):
        for i, x in enumerate(b):
            e.w8(S + 32 + (off + i) % RING, x)

    # receive: records across the ring's end, idle without content, hiding data from the stock text code
    e.w32(S + 4, now + 400)
    e.w8(fw["sct_ev_dmr_cc"], 1)
    off = 0
    for i in range(40):
        prop, data = ((0x88, bytes([i]) * 18), (0x03, bytes([i]) * 10), (0x89, bytes(12)), (0x0A, bytes([i]) * 24))[i % 4]
        burst(prop, data)
        assert go("dm_rx_store")[1] == ["store"]
        want = bytes([1, prop, 0]) if prop == 0x89 else bytes([1, prop, len(data)]) + data
        assert ring(off, len(want)) == want, i
        off += len(want)
        assert u32(8) == off
    assert off > 2 * RING
    e.w8(S + 24, 1)
    for t, hidden in ((6, 1), (7, 1), (8, 1), (10, 1), (0x86, 1), (3, 0), (1, 0), (2, 0), (9, 0), (0x11, 0)):
        burst(t, bytes(12)); n = u32(8)
        assert go("dm_rx_store")[1] == ([] if hidden else ["store"]) and u32(8) == n + (3 if t == 9 else 15), t
        assert e.r32(fw["sct_evt_mask"]) == (0x400 if hidden else 0x440)
    e.write(fw["sct_data_latched"], bytes([7, 255]) + bytes(27)); n = u32(8)
    go("dm_rx_store"); assert u32(8) == n + 27, "length clamped"

    # transmit across the ring's end, then a stock call
    fr = [bytes([t, n]) + bytes([0x30 + i]) * n for i, (t, n) in enumerate([(3, 10), (6, 10), (7, 12), (8, 18), (10, 24)])]
    e.w8(S + 26, 1); n, before = u32(8), ring(0, RING)
    burst(3, bytes(10)); go("dm_rx_store"); burst(7, bytes(12)); go("dm_rx_store")
    assert u32(8) == n and ring(0, RING) == before, "received during tx_hold"
    dst, start = int.from_bytes(bytes.fromhex("07654321"), "little"), 3 * RING - 15
    e.w32(S + 12, start); e.w32(S + 16, start)
    assert go("dm_key", dst, 0)[0] == 4, "empty ring"
    put(start, b"".join(fr))
    e.w32(S + 16, start + sum(map(len, fr))); e.w8(S + 22, 1); e.w8(S + 25, len(fr))
    e.w8(fw["rf_tx_active"], 1); assert go("dm_key", dst, 0)[0] == 2
    e.w8(fw["rf_tx_active"], 0)
    r, l = go("dm_key", dst, 0)
    assert r == 0 and l[-1] == ("cmd", 0, 2, 4) and l[0] == ("op", 1, 4, bytes.fromhex("07654321")) and l[1] == ("op", 1, 0x13, b"\xff"), (r, l)
    assert go("dm_key", dst, 1)[1][1] == ("op", 1, 0x13, b"\xfe"), "group"
    e.w8(fw["dmr_call_type"], 0x0D)                       # repeater wake-up first: stock bursts
    assert go("dm_tx_next")[1] == ["stockstep"]
    e.w8(fw["dmr_call_type"], 4)
    assert go("dm_tx_start")[1] == [("mode", b"\2\0\0"), ("publish", True, len(fr)), ("tx", fr[0])]
    for x in fr[1:]:
        assert go("dm_tx_next")[1] == [("tx", x)]
    assert go("dm_tx_next")[1] == [], "end: nothing more to the chip"
    assert e.r8(S + 21) == 0 and e.r16(S + 28) == 0 and u32(12) == u32(16)
    assert go("dm_sent", 0x5B)[1] == [("evt", 0x5A)] and go("dm_sent", 0x5B)[1] == [("evt", 0x5B)]
    assert go("dm_tx_start")[1] == ["stockstart"], "not armed: a stock text"
    e.w8(S + 21, 1); e.w8(fw["dmr_call_type"], 2)
    assert go("dm_tx_next")[1] == ["stockstep"] and e.r8(S + 21) == 0, "aborted call doesn't leak into voice"
    e.w8(fw["dmr_call_type"], 4); e.w8(S + 21, 1); e.w8(S + 22, 0)
    go("dm_tx_next"); assert e.r16(S + 28) == 1, "underrun counted"
    return "stock without a lease; RX records, idle, hiding, tx_hold; TX records, wrap, end, abort, underrun"
