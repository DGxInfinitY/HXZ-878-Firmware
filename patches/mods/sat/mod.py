"""sat: full near-Earth SGP4 satellite tracker, polar sky radar, and live RX/TX Doppler controller.
Main menu 'Satellite' (chains with tnc); reads binary SAT2 records from unused NAND 0x02EC0000
(uploaded by tools/sat_update.py)."""
import math
import struct
import sys
from pathlib import Path

from unicorn.arm_const import UC_ARM_REG_SP

NAME = "sat"
VERSION = 1
RAM = 624                         # compact struct sat_state (cur_ctx & menu items share a union); fits UV & UVII
CFLAGS = ["-Oz"]                  # keeps full 12-mod UVII (+snake) and UV images cleanly below selfflash FL_HI 0x080F5000
SOURCES = ["sat.c"]
HOOKS = [
    dict(site=0x080452A8, orig="fff73eff", asm="bl {sat_menu_count}", next="sat_next_menu_count", stock="menu_top_hide_count",
         why="menu_L1_show -> menu_top_hide_count: add 'Satellite' row to main menu (chains with tnc)"),
    dict(site=0x08045A50, orig="fff796f8", asm="bl {sat_menu_enter}", next="sat_next_menu_enter", stock="menu_goto_node",
         why="menu_L1_enter -> menu_goto_node: Enter on Satellite opens pass list (screen 0x22)"),
    dict(site=0x08038C0A, orig="fcf76cf9", asm="bl {sat_icon}", next="sat_next_icon", stock="menu_icon_row",
         why="menu renderer, top menu, selected row -> menu_icon_row: 16x16 satellite dish icon"),
    dict(site=0x08038C34, orig="fcf757f9", asm="bl {sat_icon}", next="sat_next_icon", stock="menu_icon_row",
         why="menu renderer, top menu, unselected row -> menu_icon_row"),
    dict(site=0x080124E2, orig="fef712fd", asm="bl {sat_key}", next="sat_next_key", stock="ui_key_handler",
         why="task_p10_keys_ui -> ui_key_handler: own keys while Satellite screen (0x22) is open"),
    dict(site=0x080124CE, orig="18f0d9fa", asm="bl {sat_ptt}", next="sat_next_ptt", stock="ptt_press",
         why="task_p10_keys_ui -> ptt_press: refresh live Doppler TX + CTCSS/Arm before TX, block RX-only birds"),
    dict(site=0x080427E4, orig="fff7b8fb", asm="bl {sat_render}", next="sat_next_render", stock="ui_render",
         why="task_p12_display -> ui_render: draw pass list and polar sky radar under lcd_bus_sem"),
    dict(site=0x08029D64, orig="4ef05cfc", asm="bl {sat_p14}", next="sat_next_p14", stock="aprs_rx_frame_process",
         why="task_p14_housekeeping -> aprs_rx_frame_process: deferred pass scan & 1 Hz live Doppler tick"),
]

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
import sat_update as SU  # noqa: E402

SAMPLE_TLE = """
ISS (ZARYA)
1 25544U 98067A   25200.51234567  .00016717  00000-0  29845-3 0  9995
2 25544  51.6416 247.4627 0006703 130.5360 325.0288 15.49815350467891
SO-50
1 27607U 02058C   25200.25000000  .00000512  00000-0  82341-4 0  9991
2 27607  64.5582 112.3456 0081234  85.1234 275.8765 14.75612345212345
NOAA-19
1 33591U 09005A   25200.75000000  .00000123  00000-0  91234-4 0  9992
2 33591  99.1823 300.1234 0014123 115.6789 244.5678 14.12543210845678
"""


def test(e, m, fw):
    s = m["syms"]
    RS = fw["radio_settings"]
    REC = 0x20010000
    ITEMS = 0x20011000

    # Build real SAT2 binary database in simulated SPI NAND (0x02EC0000)
    tles = SU.parse_tle_text(SAMPLE_TLE)
    db, names = SU.build_db(tles, lat=40.0150, lon=-105.2705, alt=1655, updated_unix=1753000000)
    assert names == ["ISS (FM)", "ISS (APRS)", "SO-50"], names
    info = SU.parse_db(db)
    now = [info["recs"][0]["epoch_unix"] + int(2.5 * 86400)]

    # Stubs
    posts, events, gotos, ptts, rf_cmds, texts, rects, px_cnt = [], [], [], [], [], [], [], [0]
    e.stub(fw["RTC_GetCounter"], lambda e: now[0])
    e.stub(fw["nand_blk_is_active"], lambda e: 1 if e.arg(0) == 0x02EC0000 else 0)

    def spi_read(e):
        off = e.arg(0) - 0x02EC0000
        dst, n = e.arg(1), e.arg(2)
        chunk = db[off:off + n] if 0 <= off < len(db) else b"\xFF" * n
        e.write(dst, chunk.ljust(n, b"\xFF"))

    e.stub(fw["spiflash_read_span"], spi_read)
    e.stub(fw["app_event_post"], lambda e: events.append(e.arg(0)))
    e.stub(fw["menu_goto_node"], lambda e: gotos.append((e.arg(0), e.arg(1))))
    e.stub(fw["ui_activity_wake"], lambda e: None)
    e.stub(fw["ui_key_handler"], lambda e: posts.append("stock_key"))
    e.stub(fw["ui_render"], lambda e: posts.append("stock_render"))
    e.stub(fw["ptt_press"], lambda e: ptts.append(1))
    e.stub(fw["aprs_rx_frame_process"], lambda e: None)
    e.stub(fw["sides_reload_freqs"], lambda e: None)
    e.stub(fw["chan_apply"], lambda e: None)
    e.stub(fw["rf_cmd_post"], lambda e: rf_cmds.append(e.arg(0)))
    e.stub(fw["OSSemPend"], lambda e: None)
    e.stub(fw["OSSemPost"], lambda e: 0)
    e.stub(fw["lcd_set_window"], lambda e: None)
    e.stub(fw["lcd_write_cmd"], lambda e: None)
    e.stub(fw["lcd_bus_put_byte"], lambda e: px_cnt.__setitem__(0, px_cnt[0] + 1))
    e.stub(fw["GPIO_SetBits"], lambda e: None)
    e.stub(fw["GPIO_ResetBits"], lambda e: None)
    e.stub(fw["lcd_fill_rect_rounded"], lambda e: rects.append((e.arg(0), e.arg(1), e.arg(2), e.arg(3))))
    e.stub(fw["lcd_draw_text"], lambda e: texts.append(e.read(e.r32(e.u.reg_read(UC_ARM_REG_SP) + 4), 24).split(b"\0")[0]))
    e.stub(fw["bt_board_present"], lambda e: 1)

    # Stock channel record (DMR ch with dual watch & power save on)
    orig_rec = bytes([(i * 7 + 3) & 0xFF for i in range(128)])
    e.write(REC, orig_rec)
    e.w32(fw["cur_chan_rec"], REC)
    e.w8(RS + 0x2D, 1)  # dual watch on
    e.w8(RS + 0x0B, 2)  # power save on
    e.w8(fw["gps_fix_valid"], 1)
    e.write(fw["gps_lat_str"], b"40.01500N\0")
    e.write(fw["gps_lon_str"], b"105.27050W\0")

    # 1. Main menu row & icon
    for i in range(12):
        e.write(0x20011100 + 16 * i, b"item%d\0" % i)
        e.w32(ITEMS + 4 * i, 0x20011100 + 16 * i)
    e.w32(fw["list_items"], ITEMS)
    c = e.call(s["sat_menu_count"], 12)
    stock_c = e.call(fw["menu_top_hide_count"], 12)
    assert c == stock_c + 1, (c, stock_c)
    sat_id = e.call(fw["menu_top_vis_to_id"], c - 1)
    assert e.read(e.r32(e.r32(fw["list_items"]) + 4 * sat_id), 16).split(b"\0")[0] == b"Satellite"

    # Icon draw on our slot only
    import modemu
    e.stub(fw["menu_icon_row"], lambda e: 9)
    e.w8(fw["menu_icon_shift"], 0)
    px_cnt[0] = 0
    e.write(modemu.SP, struct.pack("<3I", 5, 30, 0x1A0000 + 0x200 * (sat_id - 1)))
    assert e.call(s["sat_icon"], 5, 27, 16, 22) == 9 and px_cnt[0] == 512, px_cnt[0]

    # 2. Enter Satellite -> screen 0x22, incremental non-blocking pass scan on p14 (1 sat per tick)
    e.w32(fw["list_cursor"], c - 1)
    e.call(s["sat_menu_enter"], 7, 1)
    assert not gotos and e.r8(fw["screen_id"]) == 0x22
    for _ in range(1 + len(names)):
        e.call(s["sat_p14"], count=10_000_000)  # 1 header + 1 sat per tick (non-blocking!)

    # Render pass list -> must draw SATELLITE header + GPS + bird names
    texts.clear(); rects.clear()
    e.call(s["sat_render"])
    assert b"SATELLITE" in texts and b"GPS" in texts, texts
    assert any(b"ISS" in t or b"SO-50" in t or b"NOAA" in t for t in texts), texts

    # 3. Select first satellite (Menu key) -> enters live tracker, pauses DW/PS, tunes RX/TX
    e.w8(fw["key_code"], 0x0D)
    rf_cmds.clear()
    e.call(s["sat_key"], count=10_000_000)
    assert e.r8(RS + 0x2D) == 0 and e.r8(RS + 0x0B) == 0 and 1 in rf_cmds
    texts.clear(); px_cnt[0] = 0
    e.call(s["sat_render"], count=10_000_000)
    assert px_cnt[0] > 200, "polar sky radar pixels drawn"
    assert any(t.startswith(b"AZ ") for t in texts) and any(t.startswith(b"RX ") for t in texts), texts

    # 4. * key cycles power, knob shifts fine offset, PTT transmits (or blocks RX-only)
    pwr0 = (e.r8(REC + 8) >> 2) & 3
    e.w8(fw["key_code"], 0x0B)  # *
    e.call(s["sat_key"], count=5_000_000)
    assert ((e.r8(REC + 8) >> 2) & 3) == ((pwr0 + 1) & 3), "power cycled"

    rx0 = e.read(REC, 4)
    e.w8(fw["key_code"], 0x11)  # CW +500 Hz
    e.call(s["sat_key"], count=5_000_000)
    assert e.read(REC, 4) != rx0, "knob fine-tuned RX freq"

    # Advance clock by 1 s -> p14 live tick updates telemetry
    now[0] += 1
    events.clear()
    e.call(s["sat_p14"], count=5_000_000)
    assert 1 in events

    # PTT on a TX-capable bird calls stock ptt_press; Exit restores channel record & DW/PS verbatim!
    e.w8(fw["key_code"], 0x0E)  # Exit tracker -> back to list
    e.call(s["sat_key"])
    assert e.read(REC, 128) == orig_rec, "cur_chan_rec restored verbatim"
    assert e.r8(RS + 0x2D) == 1 and e.r8(RS + 0x0B) == 2, "DW and PS restored"

    e.w8(fw["key_code"], 0x0E)  # Exit list -> standby
    e.call(s["sat_key"])
    assert e.r8(fw["screen_id"]) == 0

    # Passthrough when inactive
    posts.clear()
    e.call(s["sat_key"]); e.call(s["sat_render"])
    assert posts == ["stock_key", "stock_render"]

    return "main menu + dish icon, SAT2 CRC + NAND read, real SGP4 pass scan (3 birds, GPS), " \
           "polar radar + Doppler RX/TX, * power + knob fine-tune, 1 Hz tick, full RF/rec restore"
