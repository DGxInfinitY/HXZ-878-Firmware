"""tnc: KISS TNC on the USB serial port (main menu "TNC Mode"), AFSK1200, full AX.25 (APRS, BBS).
Includes aprs_rx (same demod and hooks, so either/or with aprs_rx and capture). Exit from USB: C0 06 'EXIT' C0."""
import importlib.util
import struct
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location("mod_aprs_rx_for_tnc", Path(__file__).resolve().parents[1] / "aprs_rx/mod.py")
APRS = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(APRS)

NAME = "tnc"
VERSION = 3
RAM = 2664
RAM_HW_APRS = 1016                              # APRS board: no demodulator state + 256 B BLE KISS RX ring
SOURCES = ["tnc.c"]
HOOKS = APRS.HOOKS + [
    dict(site=0x08081158, orig="17f054f9", asm="bl {tnc_rx_arm}",
         why="usb_pc_link_step -> usb_cdc_rx_arm: in TNC mode consume the packet as KISS, re-arm when there's room"),
    dict(site=0x080813E4, orig="fff722ff", asm="bl {tnc_p3}",
         why="task_p3 loop -> radio_quiesce_for_pc (every 10 ms): KISS output (USB + BLE), CSMA + TX state machine"),
    dict(site=0x0806ED56, orig="fff787fb", asm="bl {tnc_prepare}",
         why="aprs_tx_frame_prepare -> aprs_build_tx_frame: our KISS frame instead of the stock one when keyed"),
    dict(site=0x08075176, orig="fff795fc", asm="bl {tnc_bt_rx}", next="tnc_next_bt_rx", stock="bt_parse_at_response",
         why="bt_rx_line_at_byte -> bt_parse_at_response: track +CONN/+DISC/+BTOFF/+READY for BLE status badge"),
    dict(site=0x0807518E, orig="fff789fc", asm="bl {tnc_bt_rx}", next="tnc_next_bt_rx", stock="bt_parse_at_response",
         why="bt_rx_line_at_byte -> bt_parse_at_response: intercept +DATA:00,<len> BLE KISS bytes in TNC mode"),
    dict(site=0x080452A8, orig="fff73eff", asm="bl {tnc_menu_count}", next="tnc_next_menu_count", stock="menu_top_hide_count",
         why="menu_L1_show -> menu_top_hide_count: one more main-menu row, 'TNC Mode: Off/On'"),
    dict(site=0x08045A50, orig="fff796f8", asm="bl {tnc_menu_enter}", next="tnc_next_menu_enter", stock="menu_goto_node",
         why="menu_L1_enter -> menu_goto_node(7, 1): Enter on our row toggles TNC mode"),
    dict(site=0x08038C0A, orig="fcf76cf9", asm="bl {tnc_icon}", next="tnc_next_icon", stock="menu_icon_row",
         why="menu renderer, top menu, selected row -> menu_icon_row: our icon on our row"),
    dict(site=0x08038C34, orig="fcf757f9", asm="bl {tnc_icon}", next="tnc_next_icon", stock="menu_icon_row",
         why="menu renderer, top menu, unselected row -> menu_icon_row"),
    dict(site=0x0803F8D8, orig="eff747fa", asm="bl {tnc_status_bar}",
         why="paint_standby -> status_bar_paint: red TNC in the status row while on"),
]
ICON = ["................", "...c.......c....", "..c..c.a.c..c...", ".c..c..a..c..c..",
        ".c..c..a..c..c..", ".c..c..a..c..c..", "..c..c.a.c..c...", "...c...a...c....",
        ".......a........", ".LLLLLLLLLLLLLL.", ".LDDDDDDDDDDDDL.", ".LDgDyDrDDkkkDL.",
        ".LDDDDDDDDDDDDL.", ".LLLLLLLLLLLLLL.", "..LL........LL..", "................"]   # = tnc.c ICON
ICON_PAL = dict(c=0x4F7A, a=0xE71C, L=0xAD55, D=0x2945, g=0x07E0, y=0xFFE0, r=0xF800, k=0x8410)

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
import afsk1200 as A  # noqa: E402

FEND, FESC, TFEND, TFESC = 0xC0, 0xDB, 0xDC, 0xDD


def kiss(cmd, body):
    out = bytearray([FEND, cmd])
    for b in body:
        out += bytes([FESC, TFEND]) if b == FEND else bytes([FESC, TFESC]) if b == FESC else bytes([b])
    return bytes(out + bytes([FEND]))


def unkiss(stream):
    frames, cur, esc = [], None, False
    for b in stream:
        if b == FEND:
            if cur:
                frames.append(bytes(cur))
            cur, esc = bytearray(), False
        elif cur is None:
            continue
        elif b == FESC:
            esc = True
        else:
            cur.append({TFEND: FEND, TFESC: FESC}.get(b, b) if esc else b)
            esc = False
    return frames


def hdlc(bits):
    """Data bits (bit-stuffed, flags unstuffed) -> frames incl. FCS."""
    out, reg, cur, ones, byte, n = [], 0, None, 0, 0, 0
    for b in bits:
        reg = ((reg << 1) | b) & 0xFF
        if reg == 0x7E:
            if cur and n == 7:
                out.append(bytes(cur))
            cur, ones, byte, n = bytearray(), 0, 0, 0
            continue
        if cur is None:
            continue
        if b:
            ones += 1
            if ones > 6:
                cur = None
                continue
        else:
            if ones == 5:
                ones = 0
                continue
            ones = 0
        byte |= b << n
        n += 1
        if n == 8:
            cur.append(byte)
            byte, n = 0, 0
    return out


def test(e, m, fw):
    hw = m.get("hw_aprs")                        # APRS board: no demod, board frames from aprs_rx_frame
    s = m["syms"]
    if hw:
        r = "APRS board: no demod hooks"
    else:
        tim6_site = next(h["site"] for h in m["mod"].HOOKS if "_tim6}" in h["asm"])   # this model's TIM6 hook site
        r = APRS.test(e, m, fw)                  # TNC off: exactly aprs_rx (also initialises the demod slice)
    posts, events, gotos, arms, sent = [], [], [], [], []
    e.stub(fw["rf_cmd_post"], lambda e: posts.append(e.arg(0)))
    e.stub(fw["app_event_post"], lambda e: events.append(e.arg(0)))
    e.stub(fw["menu_goto_node"], lambda e: gotos.append((e.arg(0), e.arg(1))))
    e.stub(fw["usb_cdc_rx_arm"], lambda e: arms.append(e.arg(0)))
    e.stub(fw["usb_ep_tx_start"], lambda e: sent.append(e.read(e.arg(2), e.arg(3))) or e.w8(fw["usb_tx_done"], 1))
    e.stub(fw["radio_quiesce_for_pc"], lambda e: None)
    bt = [0]
    e.stub(fw["bt_board_present"], lambda e: bt[0])
    REC = 0x20010000
    RS = fw["radio_settings"]
    saves = []
    e.stub(fw["settings_save_nand"], lambda e: saves.append("settings"))
    e.stub(fw["chan_rec_save_current"], lambda e: saves.append("chan"))
    e.stub(fw["sides_reload_freqs"], lambda e: None)
    e.stub(fw["chan_apply"], lambda e: None)
    tn = lambda: m["ram"] + e.read(m["ram"], m["ram_len"]).find(b"TNC1")
    lbl = lambda i: e.read(e.r32(e.r32(fw["list_items"]) + 4 * i), 16).split(b"\0")[0]

    # --- menu: the real hide count / vis->ID map, analog/digital, with/without BT board
    ITEMS = 0x20011000
    for i in range(12):
        e.write(0x20011100 + 16 * i, b"item%d\0" % i)
        e.w32(ITEMS + 4 * i, 0x20011100 + 16 * i)
    e.w32(fw["cur_chan_rec"], REC)
    for digital in (0, 1):
        for bt[0] in (0, 1):
            e.w8(REC + 8, digital)
            e.w32(fw["list_items"], ITEMS)
            c = e.call(s["tnc_menu_count"], 12)
            stock = e.call(fw["menu_top_hide_count"], 12)
            assert c == stock + 1, (digital, bt[0], c, stock)
            assert e.call(fw["menu_top_vis_to_id"], c - 1) == 12
            assert lbl(e.call(fw["menu_top_vis_to_id"], c - 1)) == b"TNC Mode: Off"
            assert [lbl(e.call(fw["menu_top_vis_to_id"], v)) for v in range(stock)] == \
                [b"item%d" % e.call(fw["menu_top_vis_to_id"], v) for v in range(stock)]
    e.w8(REC + 8, 0)
    e.w8(REC + 0x21, 0)                           # APRS Receive off: only TNC mode starts the demod
    e.w32(fw["list_count"], c)
    e.w32(fw["list_cursor"], 2)
    e.call(s["tnc_menu_enter"], 7, 1)
    assert gotos == [(7, 1)] and not posts, "other rows: stock goto"
    # boot with no saved TNC mode: nothing happens
    e.w8(RS + 0x54, 0)
    e.w8(RS + 0x2D, 1)                            # dual watch on
    e.w8(REC + 8, 0x5D)                           # main channel digital (DMR VFO)
    for _ in range(101):
        e.call(s["tnc_p3"])
    assert not saves and not posts and e.r8(tn() + 4) == 0, "boot without TNC mode"
    e.w32(fw["list_cursor"], c - 1)
    e.call(s["tnc_menu_enter"], 7, 1)
    assert gotos == [(7, 1)] and lbl(12) == b"TNC Mode: On", "our row toggles (label at once)"
    e.call(s["tnc_p3"])                           # p3 applies it
    assert e.r8(tn() + 4) == 1 and posts == [1] and events
    assert e.r8(RS + 0x2D) == 0 and e.r8(REC + 8) == 0x5C, "dual watch off, channel analog"
    assert e.r8(RS + 0x54) == 0x8F and e.r8(RS + 0x55) == 1 and saves == ["settings"], "originals saved"

    if hw:
        rx_hw(e, m, fw, s, sent)
    else:
        rx_demod(e, m, fw, s, sent, tim6_site)
    tx_and_rest(e, m, fw, s, posts, events, saves, arms, sent, REC, RS, ITEMS, c, tn, lbl)
    return r + "; TNC: menu row on the real vis->ID map (ana/dig, BT), " + \
        ("board frames->KISS (escapes, 242 B, bad CRC dropped, off = nothing)" if hw else
         "RX->KISS (escapes, 300 B frame)") + ", BLE KISS (+DATA:00, RX + 20B AT+DATA=00, TX, USB unplugged), KISS->CSMA->stock prepare+bit pump->HDLC == frame+FCS " \
        "(2 packets, TXDELAY), freq/preamble restored, offset refused, icon, EXIT; mode: dual watch/digital " \
        "off and back, persisted, restored at boot, status row"


def rx_hw(e, m, fw, s, sent):
    """APRS board: frames as aprs_rx_frame_byte leaves them ("+APRS:~" body FCS "~", len = copied - 4)."""
    seen = []
    e.stub(fw["aprs_rx_frame_process"], lambda e: seen.append(e.r8(fw["aprs_rx_frame_ready"])) or e.w8(fw["aprs_rx_frame_ready"], 0))
    e.w8(fw["usb_dev_state"], 3)
    e.w8(fw["usb_tx_done"], 1)

    def board(f, ready=1, corrupt=False):
        b = bytearray(b"+APRS:~" + f + b"~")
        if corrupt:
            b[20] ^= 1
        e.write(fw["aprs_rx_frame"], bytes(b) + b"\0")
        e.w8(fw["aprs_rx_frame_len"], len(b) - 4)
        e.w8(fw["aprs_rx_frame_ready"], ready)
        e.call(s["aprs_p14"])
        for _ in range(20):
            e.call(s["tnc_p3"])
    f1 = A.ax25_ui("N0CALL-1", "APRS", [], b"esc \xc0 fend \xdb fesc")
    f2 = A.ax25_ui("N0CALL-2", "APRS", ["WIDE1-1"], bytes(range(0x7F, 0x100)) + b"x" * 88)   # no 0x7E
    assert len(f2) == 242, len(f2)
    board(f1); board(f2); board(f1, corrupt=True); board(f1, ready=0)
    assert seen == [1, 1, 1, 0], "the stock parser still gets every frame"
    assert all(len(p) <= 63 for p in sent), "IN packets must stay below 64 (no ZLP)"
    got = unkiss(b"".join(sent))
    assert got == [b"\0" + f1[:-2], b"\0" + f2[:-2]], [g[:20] for g in got]


def rx_demod(e, m, fw, s, sent, tim6_site):
    # --- RX: demod on a non-APRS analog channel; frames to the host as KISS (incl. one too long for stock)
    e.w8(fw["tim6_audio_mode"], 0)
    e.call(s["aprs_sigdec"])
    assert e.r8(fw["tim6_audio_mode"]) == 5, "TNC mode must start the demod on any analog channel"
    e.w8(fw["usb_dev_state"], 3)
    e.w8(fw["usb_tx_done"], 1)
    f1 = A.ax25_ui("N0CALL-1", "BBS", [], b"esc \xc0 fend \xdb fesc")
    f2 = A.ax25_ui("N0CALL-2", "BBS", ["WIDE1-1"], bytes(range(256)) + b"x" * 30)       # 300+ bytes
    audio = [0.0] * 960
    for f in (f1, f2):
        audio += A.modulate(f, 9600, amp=0.45, noise=0.03) + [0.0] * 1500
    for i, v in enumerate(audio):
        e.w16(fw["adc_pc0_rx_audio"], min(255, max(0, int(128 + 120 * v))) << 4)
        e.run_from(tim6_site, regs=dict(r0=5), stack=(0x4444, 0x08000101))
        if i % 96 == 95:
            e.call(s["aprs_p14"])
            e.call(s["tnc_p3"])
    for _ in range(20):
        e.call(s["tnc_p3"])
    assert all(len(p) <= 63 for p in sent), "IN packets must stay below 64 (no ZLP)"
    got = unkiss(b"".join(sent))
    assert got == [b"\0" + f1[:-2], b"\0" + f2[:-2]], [g[:20] for g in got]


def tx_and_rest(e, m, fw, s, posts, events, saves, arms, sent, REC, RS, ITEMS, c, tn, lbl):
    # --- TX: KISS in over two packets + params, CSMA, the stock prepare + bit pump put it on air
    e.w8(fw["ana_sq_open"], 0)
    e.w8(fw["rf_tx_active"], 0)
    e.w8(fw["sig_seq_state"], 0)
    e.w32(fw["tx_freq_10hz"], 43000000)            # RF parked on the sub side (dual watch): must not matter
    e.w32(fw["tx_freq_a"], 14439000)
    e.w32(fw["rx_freq_a"], 14439000)
    e.w32(fw["aprs_tx_freq_10hz"], 14480000)
    e.w8(fw["aprs_preamble_flags"], 0x3C)
    t1 = A.ax25_ui("N0CALL", "APRS", [], b"hello \xc0\xdb world")[:-2]
    t2 = A.ax25_ui("N0CALL", "CQ", ["WIDE2-2"], b"second frame " * 15)[:-2]
    stream = kiss(0x02, b"\xff") + kiss(0x01, b"\x1e") + kiss(0x00, t1) + kiss(0x00, t2)
    pk = [stream[i:i + 64] for i in range(0, len(stream), 64)]
    posts.clear()

    def out_packet(p):
        e.write(fw["pc_buf"], p)
        e.w32(fw["usb_rx_pending_len"], len(p))
        arms.clear()
        e.call(s["tnc_rx_arm"], fw["usb_cdc_handle"])
        assert e.r32(fw["usb_rx_pending_len"]) == 0, "stock must not dispatch the packet"
        return bool(arms)
    i, armed, aired = 0, True, []
    for _ in range(60):
        if armed and i < len(pk):                   # host -> radio: a packet only lands once the EP is armed
            armed = out_packet(pk[i])
            i += 1
        elif not armed:
            arms.clear()                            # usb_rx_done still 1: stock calls the arm hook each loop
            e.call(s["tnc_rx_arm"], fw["usb_cdc_handle"])
            armed = bool(arms)
        e.w8(fw["ana_sq_open"], 1)                  # busy channel: never keys
        e.call(s["tnc_p3"])
        assert 0x16 not in posts
        e.w8(fw["ana_sq_open"], 0)
        e.call(s["tnc_p3"])
        if 0x16 in posts:
            posts.clear()
            assert e.r32(fw["aprs_tx_freq_10hz"]) == 14439000, "TX on the channel frequency"
            assert e.r8(fw["aprs_preamble_flags"]) == 45, "TXDELAY 30 -> 45 flags"
            assert e.r8(fw["aprs_tx_restore_after"]) == 1
            e.w8(fw["sig_seq_state"], 14)
            e.call(fw["aprs_tx_frame_prepare"])     # rf task: the stock function with our hook inside
            e.call(fw["afsk_state_reset"])
            bits = []
            for _ in range(20000):
                if e.r8(fw["afsk_tx_done"]):
                    break
                e.call(fw["afsk_next_bit"])        # DMA1_Channel7_IRQHandler's pair: bit, then NRZI/stuff-count reset
                bits.append(e.r8(fw["afsk_out_bit"]))
                e.call(fw["afsk_bit_advance"])
            aired += hdlc(bits)
            e.w8(fw["sig_seq_state"], 0)
            e.call(s["tnc_p3"])
            assert e.r32(fw["aprs_tx_freq_10hz"]) == 14480000 and e.r8(fw["aprs_preamble_flags"]) == 0x3C, "restored"
        if len(aired) == 2:
            break
    want = [t + struct.pack("<H", A.crc16_x25(t)) for t in (t1, t2)]
    assert aired == want, [a[:24] for a in aired]

    # --- main side with a repeater offset: frame dropped, never keyed
    drops = e.r32(m["ram"] + e.read(m["ram"], m["ram_len"]).find(b"TNC1") + 68)
    e.w32(fw["tx_freq_a"], 14939000)
    posts.clear()
    assert out_packet(kiss(0x00, t1))
    for _ in range(5):
        e.call(s["tnc_p3"])
    assert 0x16 not in posts, "keyed with TX != RX"
    assert e.r32(m["ram"] + e.read(m["ram"], m["ram_len"]).find(b"TNC1") + 68) == drops + 1
    e.w32(fw["tx_freq_a"], 14439000)

    # --- menu icon: stock draw first, then our 16x16 over our row's slot (both backgrounds); others untouched
    import modemu
    from unicorn.arm_const import UC_ARM_REG_SP
    lcd, row = [], []
    e.stub(fw["menu_icon_row"], lambda e: row.append(e.r32(e.u.reg_read(UC_ARM_REG_SP) + 8)) or 7)
    e.stub(fw["lcd_bus_put_byte"], lambda e: lcd.append(e.arg(0) & 0xFF))
    for f in ("GPIO_SetBits", "GPIO_ResetBits", "lcd_set_window", "lcd_write_cmd"):
        e.stub(fw[f], lambda e: None)

    def icon(addr):                               # 7 args: r0-r3 + 3 on the stack at entry SP
        lcd.clear(); row.clear()
        e.write(modemu.SP, struct.pack("<3I", 5, 30, addr))
        assert e.call(s["tnc_icon"], 5, 27, 0x10, 0x16) == 7 and row == [addr]
        return bytes(lcd)
    e.call(s["tnc_menu_count"], 12)
    for shift in (0, 1):
        e.w8(fw["menu_icon_shift"], shift)
        for sel, bg in ((0, 0x0000), (0x2000, 0x0254)):
            got = icon(0x1A0000 + sel + 0x200 * (11 + shift))
            want = b"".join(struct.pack(">H", ICON_PAL.get(ICON[y][x], bg)) for x in range(16) for y in range(16))
            assert got == want, "icon pixels (shift %d, sel %#x)" % (shift, sel)
        assert icon(0x1A0000 + 0x200 * (10 + shift)) == b"", "APRS icon must stay stock"
    e.w32(fw["list_items"], ITEMS)                               # some other list: not our copy
    assert icon(0x1A0000 + 0x200 * 11) == b"", "other menus' lists: untouched"
    e.call(s["tnc_menu_count"], 12)

    # --- EXIT leaves TNC mode; off = stock arm, packet left for the stock link
    posts.clear(); saves.clear()
    assert out_packet(kiss(0x06, b"EXIT"))
    assert posts == [1] and e.call(s["tnc_menu_count"], 12) and lbl(12) == b"TNC Mode: Off"
    assert e.r8(RS + 0x2D) == 1 and e.r8(REC + 8) == 0x5D and e.r8(RS + 0x54) == 0, "originals back"
    assert saves == ["settings", "chan"]

    # --- power cycle in TNC mode: comes back on, channel (reloaded with its own mode) made analog again
    e.w8(tn() + 17, 2)                            # kiss.py on: request
    e.call(s["tnc_p3"])
    assert e.r8(tn() + 4) == 1 and e.r8(RS + 0x54) == 0x8F
    e.w32(fw["OSTime"], 5000)
    e.call(s["tnc_p3"])
    e.w32(fw["OSTime"], 3)                        # warm reset: RAM state survives, OSTime restarts
    e.w8(REC + 8, 0x5D)
    saves.clear()
    for _ in range(100):
        e.call(s["tnc_p3"])
    assert e.r8(tn() + 4) == 0, "warm reset: off until the boot sync"
    e.call(s["tnc_p3"]); e.call(s["tnc_p3"])     # the step that saw the reset restarts the 100-loop delay
    assert e.r8(tn() + 4) == 1 and e.r8(REC + 8) == 0x5C and not saves, "warm reset: restored"
    e.w32(tn(), 0)                                # power cycle: RAM state gone, settings page reloaded as saved
    e.w8(REC + 8, 0x5D)
    saves.clear()
    for _ in range(100):
        e.call(s["tnc_p3"])
    t = tn()
    assert e.r8(t + 4) == 0
    e.call(s["tnc_p3"])
    assert e.r8(t + 4) == 1 and e.r8(REC + 8) == 0x5C and e.r8(RS + 0x2D) == 0 and not saves, "restored at boot"
    e.w8(REC + 1, 0x77)                           # user switched channel meanwhile: don't touch it on exit
    e.w8(REC + 8, 0x5C)
    e.w8(t + 17, 1)
    e.call(s["tnc_p3"])
    assert e.r8(t + 4) == 0 and e.r8(REC + 8) == 0x5C and e.r8(RS + 0x2D) == 1 and saves == ["settings"]

    # --- status row: full BT/P icon wipe (0x56..0x76, y 0..13); red when BT off, flashing blue when BT on waiting,
    #     solid blue when BLE connected (+CONN / +DATA:00,), cleared cleanly when TNC turns off
    drawn, fills = [], []
    e.stub(fw["status_bar_paint"], lambda e: None)
    e.stub(fw["lcd_draw_text"], lambda e: drawn.append((e.arg(0), e.read(e.r32(e.u.reg_read(UC_ARM_REG_SP) + 4), 4), e.r16(fw["ui_fg_color"]))))
    e.stub(fw["lcd_fill_rect_rounded"], lambda e: fills.append((e.arg(0), e.arg(1), e.arg(2), e.arg(3))))
    e.w8(fw["screen_id"], 0)
    e.w16(fw["ui_fg_color"], 0xFFFF)
    e.w8(fw["bt_module_ok"], 0)
    e.w8(RS + 0xB1, 0)
    e.call(s["tnc_status_bar"])
    assert not drawn and not fills, "off: nothing"
    # BT off -> solid red TNC, underlying icon box wiped full height
    e.w8(t + 4, 1)
    e.call(s["tnc_status_bar"]); e.call(s["tnc_status_bar"])
    assert drawn == [(0x58, b"TNC\0", 0xF800)] * 2 and e.r16(fw["ui_fg_color"]) == 0xFFFF
    assert fills == [(0x56, 0, 0x76, 13)] * 2, fills
    # BT on, waiting -> flashing blue (OSTime 0 = blue, OSTime 120 = blank)
    drawn.clear(); fills.clear()
    e.w8(fw["bt_module_ok"], 1); e.w8(RS + 0xB1, 1)
    e.w32(fw["OSTime"], 0)
    e.call(s["tnc_status_bar"])
    e.w32(fw["OSTime"], 120)
    e.call(s["tnc_status_bar"])
    assert drawn == [(0x58, b"TNC\0", 0x05FF)] and len(fills) == 2, (drawn, fills)
    # +CONN -> solid blue even on odd blink phase; +DISC -> back to flashing
    bt_parse = []
    e.stub(fw["bt_parse_at_response"], lambda e: bt_parse.append(1))
    e.write(fw["bt_rxbuf"], b"+CONN:00\r\n"); e.w8(fw["bt_rx_len"], 10)
    e.call(s["tnc_bt_rx"])
    drawn.clear()
    e.w32(fw["OSTime"], 120)
    e.call(s["tnc_status_bar"])
    assert drawn == [(0x58, b"TNC\0", 0x05FF)], "connected must stay solid blue"
    e.write(fw["bt_rxbuf"], b"+DISC:00\r\n"); e.w8(fw["bt_rx_len"], 10)
    e.call(s["tnc_bt_rx"])
    drawn.clear()
    e.w32(fw["OSTime"], 120)
    e.call(s["tnc_status_bar"])
    assert not drawn, "disconnected must resume flashing"
    # Turning TNC off wipes full icon box once
    fills.clear()
    e.w8(t + 4, 0)
    e.call(s["tnc_status_bar"]); e.call(s["tnc_status_bar"])
    assert fills == [(0x56, 0, 0x76, 13)], fills
    e.write(fw["pc_buf"], b"\xd0d\x04\0")
    e.w32(fw["usb_rx_pending_len"], 8)
    arms.clear()
    e.call(s["tnc_rx_arm"], fw["usb_cdc_handle"])
    assert arms == [fw["usb_cdc_handle"]] and e.r32(fw["usb_rx_pending_len"]) == 8, "TNC off: stock link untouched"

    # --- BLE KISS transport (service 0xFFE1: +DATA:00, RX and AT+DATA=00, TX, even with USB unplugged!)
    bt_tx, sem_ops = bytearray(), []
    bt_parse.clear()
    e.stub(fw["uart4_send_byte"], lambda e: bt_tx.append(e.arg(0) & 0xFF))
    e.stub(fw["OSSemPend"], lambda e: sem_ops.append(("P", e.arg(0))) or e.w8(e.arg(2), 0))
    e.stub(fw["OSSemPost"], lambda e: sem_ops.append(("V", e.arg(0))) or 0)
    e.w32(fw["bt_uart4_tx_sem"], 0x2000BEEF)
    e.w8(fw["bt_module_ok"], 1)
    e.w8(RS + 0xB1, 1)                                # BT enabled
    e.w8(fw["usb_dev_state"], 0)                      # USB unplugged!
    e.w8(t + 17, 2); e.call(s["tnc_p3"])              # TNC ON

    # 1. BLE RX (20-byte chunked +DATA:00,<len>\r\n<payload>) -> reassembled KISS frame -> RF TX!
    bt_frame = kiss(0x00, t1)
    for i in range(0, len(bt_frame), 20):
        chunk = bt_frame[i:i + 20]
        msg = ("+DATA:00,%02d\r\n" % len(chunk)).encode() + chunk
        e.write(fw["bt_rxbuf"], msg)
        e.w8(fw["bt_rx_len"], len(msg))
        e.call(s["tnc_bt_rx"])
    assert len(bt_parse) == (len(bt_frame) + 19) // 20, "stock AT cleanup must still run"
    posts.clear()
    e.w8(fw["rf_tx_active"], 0); e.w8(fw["sig_seq_state"], 0); e.w8(fw["ana_sq_open"], 0)
    e.w32(fw["rx_freq_a"], 14439000); e.w32(fw["tx_freq_a"], 14439000)
    for _ in range(120):
        e.call(s["tnc_p3"])
        if 0x16 in posts:
            e.call(s["tnc_prepare"])
            assert e.read(fw["aprs_tx_frame"] + 1, len(t1)) == t1, "BLE KISS TX payload mismatch"
            e.w8(fw["sig_seq_state"], 0)
            e.call(s["tnc_p3"])
            break
    else:
        raise AssertionError("BLE KISS frame never keyed TX")

    # 2. RF RX with USB unplugged -> streamed out UART4 in <=20-byte AT+DATA=00,<len>\r\n chunks!
    bt_tx.clear(); sem_ops.clear()
    if m.get("hw_aprs"):
        full = b"+APRS:~" + t2 + struct.pack("<H", A.crc16_x25(t2)) + b"~\0"
        e.write(fw["aprs_rx_frame"], full)
        e.w8(fw["aprs_rx_frame_len"], len(t2) + 6)
        e.w8(fw["aprs_rx_frame_ready"], 1)
        e.call(s["aprs_p14"])
    else:
        e.w8(fw["ana_rx_audio_open"], 1); e.w8(fw["rf_tx_active"], 0)
        e.w8(fw["tim6_audio_mode"], 5)
        full_t2 = t2 + struct.pack("<H", A.crc16_x25(t2))
        audio = [0.0] * 480 + A.modulate(full_t2, 9600, amp=0.45, noise=0.0) + [0.0] * 480
        for v in audio:
            e.w16(fw["adc_pc0_rx_audio"], min(255, max(0, int(128 + 120 * v))) << 4)
            e.call(s["aprs_tim6"], 5)
        e.call(s["aprs_p14"])
    for _ in range(120):
        e.call(s["tnc_p3"])
    # Parse AT+DATA=00,NN\r\n<NN bytes> packets from UART4 and verify each chunk <= 20 B and unkiss == t2
    raw_ble, pos, chunks = bytearray(), 0, 0
    while pos < len(bt_tx):
        assert bt_tx[pos:pos + 11] == b"AT+DATA=00,", bt_tx[pos:pos + 20]
        n = int(bt_tx[pos + 11:pos + 13].decode())
        assert 1 <= n <= 20 and bt_tx[pos + 13:pos + 15] == b"\r\n", (n, bt_tx[pos:pos + 16])
        raw_ble += bt_tx[pos + 15:pos + 15 + n]
        pos += 15 + n
        chunks += 1
    assert chunks >= 2 and unkiss(raw_ble) == [b"\x00" + t2], (chunks, unkiss(raw_ble))
    assert sem_ops.count(("P", 0x2000BEEF)) == chunks and sem_ops.count(("V", 0x2000BEEF)) == chunks

    # Clean exit via BLE KISS EXIT frame
    ex = kiss(0x06, b"EXIT")
    msg = ("+DATA:00,%02d\r\n" % len(ex)).encode() + ex
    e.write(fw["bt_rxbuf"], msg); e.w8(fw["bt_rx_len"], len(msg))
    e.call(s["tnc_bt_rx"]); e.call(s["tnc_p3"])
    assert e.r8(t + 4) == 0, "BLE KISS EXIT did not turn TNC off"
