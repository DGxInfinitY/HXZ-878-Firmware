"""soak.py SECONDS [MHz] : passive check of the mod on real traffic (receive only). Tunes, reads the
mod's counters, leaves the radio alone for SECONDS, reads them again plus the AGC table and filter PWM,
then puts the radio back on its own channel."""
import struct, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
import aiscap as C
from radio import Radio
r = Radio(); c = C.Cap(r)
base = r.mods()["ais"]["ram"]
F = round(float(sys.argv[2] if len(sys.argv) > 2 else 161.975) * 1e5)

def ctr():
    s = r.peek(base + 1576, 40)
    t4, = struct.unpack_from("<H", s, 0)
    frames, rep, inj, drop = struct.unpack_from("<4I", s, 12)
    b, = struct.unpack_from("<I", s, 32)
    return dict(bursts=b, type4=t4, frames=frames, repaired=rep, injected=inj, dropped=drop,
                reapplied=struct.unpack("<I", r.peek(base + 3400, 4))[0])

def chipstate():
    with c.bus():
        p0 = [c.call("at1846_read_reg", k) & 0xFFFF for k in (0x30, 0x33, 0x58)]
    with c.bus(page=1):
        p1 = [c.call("at1846_read_reg", k) & 0xFFFF for k in range(0x10)]
    return p0, p1, struct.unpack("<I", r.peek(0x40000434, 4))[0]

saved = {o: r.peek(C.SETTINGS + o, 1) for o in (0x0B, 0x2D)}
try:
    for o in saved: r.poke(C.SETTINGS + o, b"\0", any_addr=True)    # power save, dual watch (RAM only)
    c.w32(0x200003C4, F); c.w32(0x200003C8, F)
    c.call("rf_freq_select_active"); c.call("rf_cmd_post", 1); time.sleep(1.0)
    assert c.u32(C.RX_FREQ) == F
    a = ctr(); t0 = time.time()
    print("start %.4f MHz %s" % (F / 1e5, a), flush=True)
    time.sleep(float(sys.argv[1]))
    b = ctr()
    p0, p1, pwm = chipstate()
    print("after %.0f s: %s" % (time.time() - t0, {k: b[k] - a[k] for k in a}), flush=True)
    print("chip 30=%04x 33=%04x 58=%04x  AGC table %s  pwm %d" % (*p0, "all 3F44" if all(v == 0x3F44 for v in p1) else " ".join("%04x" % v for v in p1), pwm), flush=True)
finally:
    for o, v in saved.items(): r.poke(C.SETTINGS + o, v, any_addr=True)
    c.retune()
    print("restored to %.4f MHz" % (c.u32(C.RX_FREQ_A) / 1e5), flush=True)
