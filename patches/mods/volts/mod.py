"""volts: battery voltage in the status row (upper right), switchable to stock bars in Display Func."""

NAME = "volts"
VERSION = 2
RAM = 72
SOURCES = ["volts.c"]
HOOKS = [
    dict(site=0x0802EE32, orig="fff7a1f9", asm="bl {volts_paint}",
         why="status_bar_paint: battery icon draw (Volts text or stock bars icon)"),
    dict(site=0x0807BF8A, orig="fff747fe", asm="bl {volts_poll}",
         why="battery_monitor_step: battery_icon_level_update, after each new voltage"),
    dict(site=0x0804A310, orig="faf714fc", asm="bl {volts_l4_top}",
         next="volts_next_l4_top", stock="menu_list_top_update",
         why="menu_L4_show (Radio Set): append 'Batt: Volts'/'Batt: Bars' to Display Func"),
    dict(site=0x0804BF32, orig="f8f725fe", asm="bl {volts_l4_enter}",
         next="volts_next_l4_enter", stock="menu_goto_node",
         why="menu_L4_enter: Enter on our Display Func row toggles and persists battery display"),
]

BATT_MODE_OFF = 0x40


def test(e, m, fw):
    px, posts, st, bmp, saves, gotos, tops = {}, [], {}, [], [], [], []
    sy = m["syms"]

    def window(e):
        st.update(x0=e.arg(0), y0=e.arg(1), h=e.arg(3) - e.arg(1) + 1, n=0, hi=None)

    def put(e):                                      # RGB565, high byte first, column by column
        if st["hi"] is None:
            st["hi"] = e.arg(0) & 0xFF
            return
        px[st["x0"] + st["n"] // st["h"], st["y0"] + st["n"] % st["h"]] = st["hi"] << 8 | e.arg(0) & 0xFF
        st["n"] += 1
        st["hi"] = None

    def fill(e):
        x0, y0, x1, y1 = (e.arg(i) for i in range(4))
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                px[x, y] = 0

    e.stub(fw["lcd_set_window"], window)
    e.stub(fw["lcd_bus_put_byte"], put)
    e.stub(fw["lcd_fill_rect_rounded"], fill)
    e.stub(fw["lcd_write_cmd"], lambda e: None)
    e.stub(fw["lcd_draw_bitmap_1bpp"], lambda e: bmp.append((e.arg(0), e.arg(1), e.arg(2))))
    e.stub(fw["app_event_post"], lambda e: posts.append(e.arg(0)))
    e.stub(fw["settings_save_nand"], lambda e: saves.append(1))
    e.stub(fw["menu_list_top_update"], lambda e: tops.append(1))
    e.stub(fw["menu_goto_node"], lambda e: gotos.append((e.arg(0), e.arg(1))))
    for a in ("ui_popup_show", "led_red_set", "screen_low_battery_show"):
        e.stub(fw[a], lambda e: None)

    def paint(v, level=3):
        px.clear(); bmp.clear()
        e.w16(fw["battery_10mv"], v)
        e.w8(fw["battery_icon_level"], level)
        e.w32(fw["disp_dirty_bits"], 1)
        e.w16(fw["ui_fg_color"], 0xFFFF)
        e.call(fw["status_bar_paint"])
        return frozenset(p for p, c in px.items() if c), {c for c in px.values() if c}

    # 1. Volts mode (default: radio_settings[0x40] == 0)
    e.w8(fw["radio_settings"] + BATT_MODE_OFF, 0)
    e.w8(fw["screen_id"], 0)
    seen = {}
    for v in range(550, 1000):
        ink, colors = paint(v)
        assert not bmp, "icon drawn in Volts mode"
        box = set(px)
        assert colors == {0xFFFF} and min(x for x, _ in box) == 0x8C and max(x for x, _ in box) <= 0x9F, (v, colors)
        assert min(y for _, y in ink) >= 2 and max(y for _, y in ink) <= 10, v
        seen.setdefault(ink, []).append(v)
        # every paint covers the same box, so an old value can't shine through
        assert box == {(x, y) for x in range(0x8C, 0xA0) for y in range(3, 11)}, (v, len(box))
    assert len(seen) == 450, "each voltage looks different"
    assert paint(1234)[0] == paint(999)[0], "clamped"
    assert paint(610, level=0)[1] == {0xF800}, "red when low"
    e.w8(fw["screen_id"], 0x0D)
    assert not paint(792)[0], "not on menus"
    e.w8(fw["screen_id"], 0)

    # Uninitialized/stray byte (0xFF) also defaults safely to Volts
    e.w8(fw["radio_settings"] + BATT_MODE_OFF, 0xFF)
    ink_ff, _ = paint(792)
    assert not bmp and ink_ff, "stray byte must default to Volts"
    e.w8(fw["radio_settings"] + BATT_MODE_OFF, 0)

    # 2. The real poll in Volts mode: new voltage every 32 calls, repaint asked for from 20 mV on
    def poll(adc):
        posts.clear()
        e.w16(fw["adc_pc1_battery"], adc)
        for _ in range(32):
            e.call(fw["battery_monitor_step"])
        return e.r16(fw["battery_10mv"]), [p for p in posts if p == 1]

    e.w16(fw["adc_pc2_volume_knob"], 0)
    e.w8(fw["vol_pc_override"], 1)                    # keep the knob out of it
    poll(2700)
    e.w8(fw["battery_icon_level"], 3)
    v, _ = poll(2700)
    assert 700 < v < 999, v
    paint(v)
    assert poll(2700) == (v, []), "steady: no repaint"
    paint(v + 1)
    assert poll(2700) == (v, []), "10 mV: no repaint"
    for d in (2, -2, 40):
        paint(v + d)
        assert poll(2700) == (v, [1]), d
    paint(v)
    assert poll(2700) == (v, [])
    e.w8(fw["screen_id"], 0x0D)
    paint(v)
    assert poll(2500)[1] == [], "no repaint requests outside standby"
    e.w8(fw["screen_id"], 0)

    # 3. Bars mode (radio_settings[0x40] == 1): stock icon drawn, no 20 mV poll repaints
    poll(2700)                                        # settle stock bar level after poll(2500) above
    paint(v + 40)                                     # prime S->shown 400 mV away while still in Volts mode
    e.w8(fw["radio_settings"] + BATT_MODE_OFF, 1)
    ink_b, _ = paint(792, level=2)
    assert not ink_b and bmp == [(0x8C, 2, 0x16)], bmp
    e.w8(fw["battery_icon_level"], 3)
    assert poll(2700)[1] == [], "no 20 mV repaints in Bars mode"

    # 4. Settings -> Radio Set -> Display Func menu toggle (menu_path[2] == 1)
    ITEMS = 0x20011000
    for i in range(14):
        e.write(0x20011100 + 16 * i, b"disp%d\0" % i)
        e.w32(ITEMS + 4 * i, 0x20011100 + 16 * i)

    def row_str(idx):
        p = e.r32(e.r32(fw["list_items"]) + 4 * idx)
        return e.read(p, 16).split(b"\0")[0]

    # Other Radio Set submenus (menu_path[2] != 1) pass through untouched
    for sub in (0, 2, 3):
        e.w32(fw["menu_path"] + 8, sub)
        e.w32(fw["list_items"], ITEMS)
        e.w32(fw["list_count"], 14)
        e.call(sy["volts_l4_top"])
        assert e.r32(fw["list_count"]) == 14 and e.r32(fw["list_items"]) == ITEMS, sub

    # Display Func (menu_path[2] == 1): appends row 14 ("Batt: Bars" since mode==1)
    e.w32(fw["menu_path"] + 8, 1)
    e.w32(fw["list_items"], ITEMS)
    e.w32(fw["list_count"], 14)
    tops.clear()
    e.call(sy["volts_l4_top"])
    assert tops == [1] and e.r32(fw["list_count"]) == 15 and row_str(14) == b"Batt: Bars", row_str(14)

    # Enter on a stock row passes through to menu_goto_node
    gotos.clear(); saves.clear()
    e.w32(fw["list_cursor"], 3)
    e.call(sy["volts_l4_enter"], 0x1C, 1)
    assert gotos == [(0x1C, 1)] and not saves

    # Enter on our row toggles Bars -> Volts, persists to NAND, redraws in place
    gotos.clear(); posts.clear()
    e.w32(fw["list_cursor"], 14)
    e.call(sy["volts_l4_enter"], 0x1C, 1)
    assert not gotos and saves == [1] and posts == [0x607E5]
    assert e.r8(fw["radio_settings"] + BATT_MODE_OFF) == 0 and row_str(14) == b"Batt: Volts"

    # Toggle back Volts -> Bars
    e.call(sy["volts_l4_enter"], 0x1C, 1)
    assert saves == [1, 1] and e.r8(fw["radio_settings"] + BATT_MODE_OFF) == 1 and row_str(14) == b"Batt: Bars"

    return "5.50-9.99 V volts mode + stock bars mode, Display Func toggle persisted to NAND, " \
           "other submenus untouched, 20 mV repaint only in volts mode"
