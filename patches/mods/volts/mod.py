"""volts: battery voltage in the status row (upper right) instead of the battery icon."""

NAME = "volts"
VERSION = 1
RAM = 8
SOURCES = ["volts.c"]
HOOKS = [
    dict(site=0x0802EE32, orig="fff7a1f9", asm="bl {volts_paint}",
         why="status_bar_paint: battery icon draw"),
    dict(site=0x0807BF8A, orig="fff747fe", asm="bl {volts_poll}",
         why="battery_monitor_step: battery_icon_level_update, after each new voltage"),
]


def test(e, m, fw):
    px, posts, st = {}, [], {}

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
    e.stub(fw["lcd_draw_bitmap_1bpp"], lambda e: (_ for _ in ()).throw(AssertionError("icon drawn")))
    e.stub(fw["app_event_post"], lambda e: posts.append(e.arg(0)))
    for a in ("ui_popup_show", "led_red_set", "screen_low_battery_show"):
        e.stub(fw[a], lambda e: None)

    def paint(v, level=3):
        px.clear()
        e.w16(fw["battery_10mv"], v)
        e.w8(fw["battery_icon_level"], level)
        e.w32(fw["disp_dirty_bits"], 1)
        e.w16(fw["ui_fg_color"], 0xFFFF)
        e.call(fw["status_bar_paint"])
        return frozenset(p for p, c in px.items() if c), {c for c in px.values() if c}

    e.w8(fw["screen_id"], 0)
    seen = {}
    for v in range(550, 1000):
        ink, colors = paint(v)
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

    # the real poll: new voltage every 32 calls, repaint asked for from 20 mV on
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
    return "5.50-9.99 V each drawn in full inside x 0x8C-0x9F, red when low, clamped; repaint from 20 mV, " \
           "none when steady or in menus"
