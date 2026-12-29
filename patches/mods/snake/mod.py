"""snake: easter egg, in every image unless --no-snake. Hold # for more than 5 s in standby.
Knob or Up/Down turn left/right as the snake sees it, Exit leaves, Menu restarts, PTT leaves and transmits."""
import os
import random
import struct

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_SP

NAME = "snake"
VERSION = 1
RAM = 0
RAM_BOOT = 112
SOURCES = ["snake.c"]
HOOKS = [
    dict(site=0x08029CC6, orig="52f086fb", asm="bl {snake_tick}",
         why="task_p14_housekeeping_loop -> encoder_poll: # key timer and game clock"),
    dict(site=0x080124E2, orig="fef712fd", asm="bl {snake_key}", next="snake_next_key", stock="ui_key_handler",
         why="task_p10_keys_ui -> ui_key_handler: the game owns the keys while open"),
    dict(site=0x080124CE, orig="18f0d9fa", asm="bl {snake_ptt}", next="snake_next_ptt", stock="ptt_press",
         why="task_p10_keys_ui -> ptt_press: back to standby before TX"),
    dict(site=0x080427E4, orig="fff7b8fb", asm="bl {snake_render}", next="snake_next_render", stock="ui_render",
         why="task_p12_display -> ui_render: draw the game screen (0x22)"),
]

W, H, CELLS = 20, 14, 280
OFF, START, PLAY, OVER = range(4)
HASH, MENU, EXIT, UP, DOWN, CW, CCW = 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x12
SCREEN = 0x22
DELTA = ((0, -1), (1, 0), (0, 1), (-1, 0))
C_FIELD, C_BODY, C_HEAD, C_FOOD = 0x0000, 0x07E0, 0xFFE0, 0xF800


def test(e, m, fw):
    S, sy = m["boot_ram"], m["syms"]
    RS = fw["radio_settings"]
    call = lambda n: e.call(sy[n])
    log = {k: [] for k in ("key", "ptt", "render", "post", "wake", "sem", "enc", "text")}
    fb = [[None] * 160 for _ in range(128)]
    win = [0] * 6

    def window(e):
        win[:4] = [e.arg(i) for i in range(4)]
        assert win[0] <= win[2] < 160 and win[1] <= win[3] < 128, win
        win[4:] = [0, 0]

    def wr_pulse(u, access, addr, size, value, _):
        if value != 1 << 13:
            return
        b = e.r32(0x4001180C) >> 7 & 0xFF
        bus.append(1)
        n, win[4] = win[4], win[4] + 1
        if n & 1:                                     # the panel fills y first, then x
            hh = win[3] - win[1] + 1
            fb[win[1] + n // 2 % hh][win[0] + n // 2 // hh] = win[5] << 8 | b
        win[5] = b

    e.u.hook_add(UC_HOOK_MEM_WRITE, wr_pulse, begin=0x40010C14, end=0x40010C17)

    def picker_close(e):
        if e.r8(fw["screen_id"]) in (0x0E, 0x0F):
            e.w8(fw["screen_id"], 0)

    for n, fn in (("encoder_poll", lambda e: log["enc"].append(1)), 
                  ("ui_key_handler", lambda e: log["key"].append(e.r8(fw["key_code"]))),
                  ("ptt_press", lambda e: log["ptt"].append(e.r8(fw["screen_id"]))),
                  ("ui_render", lambda e: log["render"].append(1)), ("ui_activity_wake", lambda e: log["wake"].append(1)),
                  ("app_event_post", lambda e: log["post"].append(e.arg(0))), ("quick_picker_close", picker_close),
                  ("lcd_set_window", window), ("lcd_write_cmd", lambda e: None),
                  ("lcd_text_centered", lambda e: log["text"].append(1)),
                  ("OSSemPend", lambda e: log["sem"].append(1)), ("OSSemPost", lambda e: log["sem"].append(-1))):
        e.stub(fw[n], fn)

    # Emulating the LCD bus byte by byte is slow: bus_frames() runs the real fill(), elsewhere it's a rectangle
    bus = []

    def rect(e):
        x0, y0, x1, y1 = (e.arg(i) for i in range(4))
        assert x0 <= x1 < 160 and y0 <= y1 < 128, (x0, y0, x1, y1)
        c = e.r32(e.u.reg_read(UC_ARM_REG_SP))
        for y in range(y0, y1 + 1):
            fb[y][x0:x1 + 1] = [c] * (x1 + 1 - x0)

    e.stub(sy["fill"], rect)

    def bus_frame():
        """Draw the pending frame through the real bus code and as rectangles: same pixels."""
        dirty, before = e.r8(S + 1), [row[:] for row in fb]
        call("snake_render")
        want = [row[:] for row in fb]
        fb[:] = before
        e.w8(S + 1, dirty)
        del e.stubs[sy["fill"] & ~1]
        bus.clear()
        call("snake_render")
        e.stubs[sy["fill"] & ~1] = rect
        assert bus and fb == want, "LCD bus output differs from the rectangles"

    now = [1000]
    mode = lambda: e.r8(S)
    screen = lambda: e.r8(fw["screen_id"])

    def reset(scr=0):
        e.write(S, bytes(m["boot_len"]))              # as after a boot
        for g in ("key_matrix_now", "rf_tx_active", "factory_test_mode", "scan_mode", "popup_id", "key_long_press"):
            e.w8(fw[g], 0)
        e.w8(RS + 0x4E, 0)
        e.w8(fw["screen_id"], scr)
        tick()

    def tick(dt=2):
        """One p14 pass, dt OSTime ticks after the last."""
        now[0] = (now[0] + dt) & 0xFFFFFFFF
        e.w32(fw["OSTime"], now[0])
        call("snake_tick")

    def press(k, long=0):
        e.w8(fw["key_code"], k)
        e.w8(fw["key_long_press"], long)
        call("snake_key")
        e.w8(fw["key_long_press"], 0)

    # key_post_wait -> p10's snake_key: a tail jump inside the emulated firmware, returning to snake_tick
    post_asm = 0x20017000                             # ldrb key_post_code -> key_code; b snake_key
    code = struct.pack("<HHHHHH", 0x4802, 0x7800, 0x4902, 0x7008, 0x4902, 0x4708)
    e.write(post_asm, code + struct.pack("<III", fw["key_post_code"], fw["key_code"], sy["snake_key"] | 1))
    e.redirect(fw["key_post_wait"], post_asm)

    def hold(ticks, scr=0, **g):
        reset(scr)
        for k, v in g.items():
            e.w8(fw[k], v)
        e.w8(fw["key_matrix_now"], HASH)
        tick()
        for _ in range(ticks // 2):
            tick()

    # 1. closed: every hook passes through
    reset()
    n = len(log["enc"])
    tick(); press(HASH); call("snake_ptt"); call("snake_render")
    assert len(log["enc"]) == n + 1 and log["key"] == [HASH] and log["ptt"] == [0] and log["render"] == [1]

    # 2. opening: more than 5 s, from standby and from the zone list the press opened
    for scr in (0, 0x0F):
        hold(1000, scr)
        assert mode() == OFF and screen() == scr, "opened at 5 s or earlier"
        tick()
        assert mode() == PLAY and screen() == SCREEN, (mode(), screen())
    e.w8(fw["key_code"], EXIT); call("snake_key")
    assert mode() == OFF and screen() == 0
    for _ in range(1200):
        tick()
    assert mode() == OFF, "reopened without releasing #"
    e.w8(fw["key_matrix_now"], 0); tick(); e.w8(fw["key_matrix_now"], HASH)
    for _ in range(505):
        tick()
    assert mode() == PLAY, "release and hold again"
    reset()                                           # two short presses don't add up
    for _ in range(3):
        e.w8(fw["key_matrix_now"], HASH)
        for _ in range(300):
            tick()
        e.w8(fw["key_matrix_now"], 0); tick()
    assert mode() == OFF
    for scr, g in ((0x0D, {}), (9, {}), (1, {}), (SCREEN, {}), (0, dict(rf_tx_active=1)), (0, dict(factory_test_mode=1)),
                   (0, dict(scan_mode=2))):
        hold(1100, scr, **g)
        assert mode() == OFF and screen() == scr, (scr, g)
    now[0] = 0xFFFFFF00                               # OSTime wraps during the hold
    hold(1002)
    assert mode() == PLAY

    # 3. play against a reference model; the screen must show the model's state after every step
    def cells():
        head, tail, food, ln, first = struct.unpack("<5H", e.read(S + 12, 10))
        body = e.read(S + 40, CELLS // 4)
        x, y = tail % W, tail // W
        out = [(x, y)]
        for i in range(ln - 1):
            j = (first + i) % CELLS
            d = body[j >> 2] >> (j & 3) * 2 & 3
            x, y = x + DELTA[d][0], y + DELTA[d][1]
            out.append((x, y))
        assert out[-1] == (head % W, head // W), "chain doesn't end at the head"
        return out, (food % W, food // W)

    def shown(snake, food):
        for y in range(H):
            for x in range(W):
                want = C_HEAD if (x, y) == snake[-1] else C_BODY if (x, y) in snake else C_FOOD if (x, y) == food else C_FIELD
                got = {fb[16 + 8 * y + j][8 * x + i] for j in (0, 6) for i in (0, 6)}
                assert got == {want}, ((x, y), got, want)
                assert fb[16 + 8 * y + 7][8 * x + 7] == C_FIELD

    def step_ticks(ln):
        return max(14, 36 - ln // 4)

    rnd = random.Random(1)
    bus_left = [1] * 12                               # the first steps of play: bus-level frames

    def play(turns, steps, pick, check=1):
        """pick(snake, food, dir) -> turn; returns (snake, alive, steps done)"""
        snake, food = cells()
        d = e.r8(S + 10)
        for n in range(steps):
            t = pick(snake, food, d)
            if t:
                press(turns[t])
                d = (d + t) % 4
            now[0] += step_ticks(len(snake)) - 1
            tick(0)
            assert cells()[0] == snake, "stepped too early"
            tick(1)
            nx = (snake[-1][0] + DELTA[d][0], snake[-1][1] + DELTA[d][1])
            eat = nx == food
            rest = snake if eat else snake[1:]
            if not (0 <= nx[0] < W and 0 <= nx[1] < H) or nx in rest:
                assert mode() == OVER, "missed a collision at %r" % (nx,)
                return snake, False, n
            snake = rest + [nx]
            if len(snake) == CELLS:
                assert mode() == OVER
                return snake, True, n
            assert mode() == PLAY, "false collision at %r" % (nx,)
            got, f2 = cells()
            assert got == snake and f2 not in snake and (eat or f2 == food), (got[-3:], snake[-3:], f2)
            food = f2
            if check and n % check == 0:
                bus_frame() if bus_left and bus_left.pop() else call("snake_render")
                shown(snake, food)
        return snake, True, steps

    bus_frame()                                       # full repaint
    shown(*cells())
    assert cells()[0] == [(4, 7), (5, 7), (6, 7)]
    knob, keys = {1: CW, 3: CCW}, {1: DOWN, 3: UP}

    # turns are the snake's own left and right: a right-hand square (knob), then a left-hand one (keys)
    seq = iter([1, 0, 1, 0, 1, 0, 1, 0])
    s, alive, _ = play(knob, 8, lambda *a: next(seq))
    assert alive
    seq = iter([3, 0, 3, 0, 3, 0, 3, 0])
    s, alive, _ = play(keys, 8, lambda *a: next(seq))
    assert alive

    def greedy(snake, food, d):
        best = []
        for t in (0, 1, 3):
            nd = (d + t) % 4
            c = (snake[-1][0] + DELTA[nd][0], snake[-1][1] + DELTA[nd][1])
            if 0 <= c[0] < W and 0 <= c[1] < H and c not in snake[1:]:
                best.append((abs(c[0] - food[0]) + abs(c[1] - food[1]), rnd.random(), t))
        return min(best)[2] if best else 0

    longest = 0
    for g in range(4):
        s, alive, n = play(knob if g & 1 else keys, 1500, greedy)
        longest = max(longest, len(s))
        assert not alive and mode() == OVER and n > 20
        press(UP); press(CW); assert mode() == OVER
        press(MENU); tick()
        assert mode() == PLAY and len(cells()[0]) == 3 and struct.unpack("<H", e.read(S + 24, 2))[0] == longest
        call("snake_render"); shown(*cells())
    assert longest > 15, longest

    # walls: straight ahead from the start, and row ends don't wrap
    s, alive, _ = play(knob, 30, lambda *a: 0)
    assert not alive and s[-1][0] == W - 1

    # fill the board on a Hamiltonian cycle: the ring wraps, food always lands on a free cell, a win ends it
    press(MENU); tick()

    def cycle(c):                                     # column 0 is the way back up, the rest a zigzag
        x, y = c
        if x == 0:
            return (0, y - 1) if y else (1, 0)
        if y % 2 == 0:
            return (x + 1, y) if x < W - 1 else (x, y + 1)
        return (x - 1, y) if x > 1 or y == H - 1 else (x, y + 1)

    def follow(snake, food, d):
        n = cycle(snake[-1])
        t = (DELTA.index((n[0] - snake[-1][0], n[1] - snake[-1][1])) - d) % 4
        return 1 if t == 2 else t                     # the start may face the wrong way round
    if not os.environ.get("D878_SNAKE_FULL"):         # selftest.sh plays the whole board once
        path = [(1, 0)]
        while len(path) < 255:
            path.append(cycle(path[-1]))
        first, body = 200, bytearray(CELLS // 4)      # a ring that wraps, tail to head along the cycle
        for i, (a, b) in enumerate(zip(path, path[1:])):
            j = (first + i) % CELLS
            body[j >> 2] |= DELTA.index((b[0] - a[0], b[1] - a[1])) << (j & 3) * 2
        idx = lambda c: c[1] * W + c[0]
        e.write(S + 40, body)
        e.write(S + 12, struct.pack("<5H", idx(path[-1]), idx(path[0]), idx(cycle(path[-1])), len(path), first))
        e.w8(S + 10, DELTA.index((path[-1][0] - path[-2][0], path[-1][1] - path[-2][1])))
        e.w8(S + 1, 1)                                # everything to be repainted
    s, alive, n = play(knob, 60000, follow, check=97)
    assert alive and len(s) == CELLS and mode() == OVER, (len(s), n)
    call("snake_render")

    # 4. held Up/Down repeats don't turn; at most two turns wait, so a quick pair is a U-turn
    press(MENU); tick()
    press(DOWN, long=1); assert e.r8(S + 8) == e.r8(S + 9)
    for _ in range(5):
        press(CW)
    assert (e.r8(S + 8) - e.r8(S + 9)) & 0xFF == 2
    for _ in range(2):
        tick(40)
    assert e.r8(S + 10) == 3 and mode() == PLAY

    # 5. a popup pauses the game and is painted by stock; the field comes back afterwards
    before = cells(); log["render"].clear()
    e.w8(fw["popup_id"], 7); call("snake_render")
    for _ in range(100):
        tick(10)
    assert cells() == before and log["render"] == [1]
    e.w8(fw["popup_id"], 0); log["post"].clear(); tick()
    assert log["post"] and cells() == before
    for row in fb:
        row[:] = [None] * 160
    call("snake_render"); shown(*cells())

    # 6. ways out: stock screen, PTT, Exit, 30 s after a game over
    e.w8(fw["screen_id"], 9); log["key"].clear(); press(UP); call("snake_render"); tick()
    assert mode() == OFF and screen() == 9 and log["key"] == [UP]
    for out in ("ptt", "exit", "idle"):
        hold(1002); assert mode() == PLAY
        e.w8(fw["key_matrix_now"], 0)
        if out == "ptt":
            log["ptt"].clear(); call("snake_ptt")
            assert log["ptt"] == [0], "PTT reached stock with the game screen up"
        elif out == "exit":
            press(EXIT)
        else:
            while mode() == PLAY:
                tick(40)
            tick(5990); assert mode() == OVER
            tick(20)
        assert mode() == OFF and screen() == 0 and log["post"][-1] == 0xFFFFFFFF, out
    assert sum(log["sem"]) == 0
    return "5 s hold gate (both screens, blocked cases, OSTime wrap), play vs model + screen, full board, turns, popup, exits"
