"""finevol: the volume knob sets the speaker gain in 1 dB steps (21-36 of them, depending on Max Vol Level)
instead of stock's 15 uneven ones."""

NAME = "finevol"
VERSION = 1
RAM = 8
SOURCES = ["finevol.c"]
HOOKS = [
    dict(site=0x08004756, orig="77f06ffc", asm="bl {finevol_init}",
         why="main: battery_volume_init (first knob reading)"),
    dict(site=0x0807BFB0, orig="fff7f4fe", asm="bl {finevol_level}",
         why="battery_monitor_step: vol_knob_level() -> fine level"),
    dict(site=0x0807BFE2, orig="fff79cfe", asm="bl {finevol_set}",
         why="battery_monitor_step: vol_level_set, knob up or refresh"),
    dict(site=0x0807BFF8, orig="fff791fe", asm="bl {finevol_set}",
         why="battery_monitor_step: vol_level_set, knob down"),
    dict(site=0x08083D7C, orig="08f0dcf9", asm="bl {finevol_gain}",
         why="vol_codec_gain_send: sct_op_dispatch(2, 0xD, 0, &gain, 1)"),
    dict(site=0x080418C2, orig="e9f7a4ff", asm="bl {finevol_bar}",
         why="popup_paint: volume bar, filled part"),
    dict(site=0x08041964, orig="e9f753ff", asm="bl {finevol_bar_rest}",
         why="popup_paint: volume bar, empty part"),
]

GAIN_DB = list(range(-6, 30))


def test(e, m, fw):
    rs = fw["radio_settings"]
    sent, popups, fm, bars = [], [], [], []

    def dispatch(e):
        if e.arg(1) == 0xD:
            c = e.r8(e.arg(3))
            sent.append(c - 64 if c > 31 else c)
        return 0
    e.stub(fw["sct_op_dispatch"], dispatch)
    e.stub(fw["ui_popup_show"], lambda e: popups.append(e.arg(0)))
    e.stub(fw["fm_set_volume"], lambda e: fm.append(e.arg(0)))
    for a in ("ui_activity_wake", "dmr_bb_cmd_enqueue", "delay_ms", "app_event_post", "led_red_set",
              "status_bar_paint", "screen_low_battery_show"):
        e.stub(fw[a], lambda e: None)
    e.stub(fw["lcd_fill_rect_rounded"], lambda e: bars.append((e.arg(0), e.arg(2))))

    def settings(spk, ear=1, plugged=0):
        e.w8(rs + 0x3B, spk)
        e.w8(rs + 0x52, ear)
        e.w8(fw["earphone_plugged"], plugged)

    def gains_for(maxvol):                          # from stock's own table
        return e.r8(fw["vol_gain_idx"] + maxvol * 15 + 14) + 1

    def poll(knob):
        """One averaged knob reading through the real battery_monitor_step -> (gain sent or None, popup?)"""
        sent.clear(), popups.clear(), fm.clear()
        e.w16(fw["adc_pc2_volume_knob"], knob)
        for _ in range(4):
            e.call(fw["battery_monitor_step"])
        assert len(sent) <= 1
        return (sent[0] if sent else None), bool(popups)

    def boot(knob):
        e.w16(fw["adc_pc2_volume_knob"], knob)
        e.call(m["syms"]["finevol_init"])

    e.w16(fw["adc_pc1_battery"], 3000)
    e.w8(rs + 0x47, 1)                              # volume popup on
    e.w8(rs + 0x21, 1)                              # FM radio on: the FM chip gets the volume too
    level, cur = fw["vol_level"], fw["vol_level_cur"]

    counts = []
    for maxvol in range(9):
        settings(maxvol)
        n = gains_for(maxvol)
        counts.append(n)
        boot(0)
        assert poll(0) == (None, False), "nothing changes after boot"
        assert e.r8(level) == 0
        seen, levels = [], [0]
        for knob in range(0, 4096, 8):              # sweep up: every gain once, in order, 1 dB apart
            g, pop = poll(knob)
            if g is None:
                continue
            assert pop and fm == [e.r8(level)] and e.r8(level) <= 15
            seen.append(g)
            levels.append(e.r8(level))
        assert seen == GAIN_DB[:n], (maxvol, seen)
        assert levels == sorted(levels) and set(levels) == set(range(16)), levels
        down = [g for g, _ in (poll(k) for k in range(4095, -1, -8)) if g is not None]
        assert down[:n] == GAIN_DB[:n - 1][::-1] + [-6], (maxvol, down)
        assert e.r8(level) == 0 and e.r8(cur) == 0, "muted at the bottom"
    assert counts == [21, 21, 24, 26, 28, 30, 32, 34, 36], counts

    # noise: +-20 counts around every position settles, no matter where the knob was at boot
    settings(8)
    for knob in range(200, 3900, 37):
        boot(knob)
        n = sum(poll(knob + d)[0] is not None for d in (0, 20, -20, 20, -20, 0, 20, -20))
        assert n <= 1, ("chatter", knob, n)

    # Max Vol changed (menu/PF key store 0xFF), earphone plugged: new range, no popup
    settings(8, ear=2)
    boot(4000)
    poll(4000)
    settings(3, ear=2)
    e.w8(cur, 0xFF)
    assert poll(4000) == (GAIN_DB[25], False)
    settings(3, ear=2, plugged=1)
    e.w8(cur, 0xFF)
    assert poll(4000) == (GAIN_DB[23], False)

    # a baseband restart resends the gain on its own; a stale level is held to the new maximum
    settings(8)
    boot(4000)
    settings(1)
    sent.clear()
    e.call(fw["vol_codec_gain_send"], e.r8(level))
    assert sent == [GAIN_DB[20]]

    # test modes: stock levels and gains
    settings(8)
    for flag, knob, want in (("factory_test_mode", 2000, 7), ("bt_factory_test", 2000, 15)):
        boot(100)
        e.w8(fw[flag], 1)
        g, _ = poll(knob)
        assert e.r8(level) == e.r8(cur) == want, (flag, e.r8(level))
        assert g == GAIN_DB[e.r8(fw["vol_gain_idx"] + 8 * 15 + want - 1)], (flag, g)
        assert poll(knob)[0] is None
        e.w8(fw[flag], 0)
    boot(2000)
    e.w8(fw["vol_pc_override"], 1)
    sent.clear()
    e.call(fw["vol_codec_gain_send"], 4)
    assert sent == [GAIN_DB[18]] and poll(4000)[0] is None
    e.w8(fw["vol_pc_override"], 0)

    # popup bar, through the real painter
    e.w8(fw["popup_id"], 1)

    def bar(knob):
        boot(knob)
        bars.clear()
        e.w32(fw["disp_dirty_bits"], 0x20000000)
        e.call(fw["popup_paint"])
        return list(bars)
    assert bar(0)[-1] == (0x21, 0x7B), "muted: empty"
    assert bar(4095)[-1] == (0x21, 0x7B), "maximum: full"
    ends = []
    for knob in range(0x80, 0xF50, 40):
        full, rest = bar(knob)[-2:]
        assert full[0] == 0x21 and rest == (full[1] + 1, 0x7B), (knob, full, rest)
        ends.append(full[1])
    assert ends == sorted(ends) and len(set(ends)) >= 35 and ends[-1] <= 0x7B, ends
    return "every gain -6 dB..maximum in 1 dB steps for all 9 Max Vol settings (%s), up and down, mute, noise, " \
           "Max Vol/earphone change, baseband restart, test modes = stock, popup bar" % "/".join(map(str, counts))
