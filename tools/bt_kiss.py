#!/usr/bin/env python3
"""Wireless BLE KISS TNC client and TCP/PTY bridge for AnyTone D878UV / D878UVII Plus.

Connects to the stock ET12_AQQX Bluetooth module's BLE GATT UART service (0xFFE1:
0xFFE2 Notify / 0xFFE3 Write) with no pairing PIN and no BT-chip reflashing, bridging
KISS frames to/from the radio's `tnc` mod (v2+).

Usage:
  tools/bt_kiss.py scan
  tools/bt_kiss.py listen [--addr 00:1B:10:4F:5D:47]
  tools/bt_kiss.py send N0CALL APZTNC ">hello via BLE" [-p WIDE1-1,WIDE2-1]
  tools/bt_kiss.py bridge [--tcp 127.0.0.1:8001] [--pty /tmp/ttyBTKISS]
  tools/bt_kiss.py exit [--addr 00:1B:10:4F:5D:47]
  tools/bt_kiss.py selftest
"""
import argparse
import asyncio
import os
import pty
import sys
import termios
from pathlib import Path

SVC_UUID = "0000ffe1-0000-1000-8000-00805f9b34fb"
TX_NOTIFY_UUID = "0000ffe2-0000-1000-8000-00805f9b34fb"   # Radio -> Host
RX_WRITE_UUID = "0000ffe3-0000-1000-8000-00805f9b34fb"    # Host -> Radio

FEND, FESC, TFEND, TFESC = 0xC0, 0xDB, 0xDC, 0xDD
BLE_CHUNK = 20
BLE_PACE_S = 0.025


def kiss_encode(cmd, body):
    out = bytearray([FEND, cmd & 0xFF])
    for b in body:
        if b == FEND:
            out += bytes([FESC, TFEND])
        elif b == FESC:
            out += bytes([FESC, TFESC])
        else:
            out.append(b)
    out.append(FEND)
    return bytes(out)


class KissDecoder:
    def __init__(self):
        self.buf = None
        self.esc = False

    def feed(self, data):
        frames = []
        for b in data:
            if b == FEND:
                if self.buf:
                    frames.append(bytes(self.buf))
                self.buf = bytearray()
                self.esc = False
            elif self.buf is None:
                continue
            elif b == FESC:
                self.esc = True
            else:
                if self.esc:
                    b = FEND if b == TFEND else FESC if b == TFESC else b
                    self.esc = False
                self.buf.append(b)
        return frames


def _enc_call(call, last=False):
    parts = call.upper().split("-")
    base = parts[0].ljust(6)[:6]
    ssid = int(parts[1]) if len(parts) > 1 else 0
    return bytes((ord(c) << 1) & 0xFE for c in base) + bytes([0x60 | ((ssid & 0x0F) << 1) | (1 if last else 0)])


def encode_ax25(src, dst, info, path=()):
    addrs = [dst, src] + list(path)
    out = bytearray()
    for i, c in enumerate(addrs):
        out += _enc_call(c, last=(i == len(addrs) - 1))
    out += b"\x03\xf0" + (info.encode("latin1") if isinstance(info, str) else info)
    return bytes(out)


def _dec_call(raw):
    call = "".join(chr(b >> 1) for b in raw[:6]).strip()
    ssid = (raw[6] >> 1) & 0x0F
    return f"{call}-{ssid}" if ssid else call


def decode_ax25_tnc2(frame):
    if len(frame) < 16:
        return frame.hex()
    addrs, pos = [], 0
    while pos + 7 <= len(frame):
        addrs.append(_dec_call(frame[pos:pos + 7]))
        last = frame[pos + 6] & 1
        pos += 7
        if last:
            break
    if len(addrs) < 2 or pos + 2 > len(frame):
        return frame.hex()
    dst, src, digis = addrs[0], addrs[1], addrs[2:]
    info = frame[pos + 2:].decode("latin1", errors="replace")
    via = ("," + ",".join(digis)) if digis else ""
    return f"{src}>{dst}{via}:{info}"


def chunk_bytes(data, size=BLE_CHUNK):
    return [data[i:i + size] for i in range(0, len(data), size)]


def _is_anytone(dev, adv):
    name = (dev.name or (adv.local_name if adv else "") or "").upper()
    uuids = [u.lower() for u in (adv.service_uuids if adv else [])]
    return name.startswith("ELET_") or SVC_UUID in uuids


async def find_radio(addr=None, timeout=6.0):
    from bleak import BleakScanner
    if addr:
        return addr
    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    cands = []
    for d, adv in found.values():
        if _is_anytone(d, adv):
            cands.append((adv.rssi if adv else -99, d.address, d.name or ""))
    if not cands:
        raise RuntimeError("No AnyTone BLE radio (ELET_AGHF_LE*) found. Turn Bluetooth ON on the radio.")
    cands.sort(reverse=True)
    rssi, mac, name = cands[0]
    print(f"Found {name} ({mac}, RSSI {rssi} dBm)", file=sys.stderr)
    return mac


async def ble_write_chunks(client, data):
    for chunk in chunk_bytes(data, BLE_CHUNK):
        await client.write_gatt_char(RX_WRITE_UUID, chunk, response=False)
        await asyncio.sleep(BLE_PACE_S)


async def cmd_scan(args):
    from bleak import BleakScanner
    found = await BleakScanner.discover(timeout=args.timeout, return_adv=True)
    any_hit = False
    for d, adv in sorted(found.values(), key=lambda kv: -(kv[1].rssi if kv[1] else -99)):
        if _is_anytone(d, adv):
            any_hit = True
            print(f"{d.address}  {d.name or '?':20s}  RSSI={adv.rssi} dBm")
    if not any_hit:
        print("No AnyTone BLE radios found (ensure Radio Menu -> Bluetooth -> BT On).")


async def cmd_listen(args):
    from bleak import BleakClient
    mac = await find_radio(args.addr)
    dec = KissDecoder()

    def on_notify(_sender, data):
        for fr in dec.feed(data):
            if fr and (fr[0] & 0x0F) == 0:
                print(decode_ax25_tnc2(fr[1:]), flush=True)

    async with BleakClient(mac) as client:
        await client.start_notify(TX_NOTIFY_UUID, on_notify)
        print(f"Listening on BLE {mac} (Ctrl-C to stop)...", file=sys.stderr)
        try:
            while client.is_connected:
                await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            pass


async def cmd_send(args):
    from bleak import BleakClient
    mac = await find_radio(args.addr)
    path = [p.strip() for p in args.path.split(",") if p.strip()] if args.path else []
    ax = encode_ax25(args.src, args.dst, args.info, path)
    payload = bytearray()
    if args.txdelay is not None:
        payload += kiss_encode(0x01, bytes([args.txdelay & 0xFF]))
    payload += kiss_encode(0x00, ax)
    async with BleakClient(mac) as client:
        await ble_write_chunks(client, bytes(payload))
    print(f"Sent {len(ax)} B AX.25 ({len(payload)} B KISS) over BLE to {mac}")


async def cmd_exit(args):
    from bleak import BleakClient
    mac = await find_radio(args.addr)
    async with BleakClient(mac) as client:
        await ble_write_chunks(client, kiss_encode(0x06, b"EXIT"))
    print(f"Sent KISS EXIT over BLE to {mac}")


async def cmd_bridge(args):
    from bleak import BleakClient
    mac = await find_radio(args.addr)
    tcp_clients = set()
    tx_queue = asyncio.Queue()
    pty_master = None
    pty_link = None

    if args.pty:
        pty_master, pty_slave = pty.openpty()
        attrs = termios.tcgetattr(pty_slave)
        attrs[0] = attrs[1] = attrs[3] = 0
        attrs[2] |= termios.CS8 | termios.CREAD | termios.CLOCAL
        termios.tcsetattr(pty_slave, termios.TCSANOW, attrs)
        slave_name = os.ttyname(pty_slave)
        pty_link = Path(args.pty)
        if pty_link.exists() or pty_link.is_symlink():
            pty_link.unlink()
        pty_link.symlink_to(slave_name)
        print(f"KISS PTY ready: {pty_link} -> {slave_name}", file=sys.stderr)

        loop = asyncio.get_running_loop()
        def _on_pty_read():
            try:
                data = os.read(pty_master, 256)
                if data:
                    tx_queue.put_nowait(data)
            except OSError:
                pass
        loop.add_reader(pty_master, _on_pty_read)

    server = None
    if args.tcp:
        host, port_s = args.tcp.rsplit(":", 1) if ":" in args.tcp else ("127.0.0.1", args.tcp)
        port = int(port_s)

        async def handle_tcp(reader, writer):
            peer = writer.get_extra_info("peername")
            tcp_clients.add(writer)
            print(f"TCP KISS client connected: {peer}", file=sys.stderr)
            try:
                while True:
                    data = await reader.read(512)
                    if not data:
                        break
                    await tx_queue.put(data)
            finally:
                tcp_clients.discard(writer)
                writer.close()
                print(f"TCP KISS client disconnected: {peer}", file=sys.stderr)

        server = await asyncio.start_server(handle_tcp, host, port)
        print(f"KISS TCP server listening on {host}:{port}", file=sys.stderr)

    def on_notify(_sender, data):
        raw = bytes(data)
        for w in list(tcp_clients):
            try:
                w.write(raw)
            except Exception:
                tcp_clients.discard(w)
        if pty_master is not None:
            try:
                os.write(pty_master, raw)
            except OSError:
                pass

    try:
        while True:
            try:
                async with BleakClient(mac) as client:
                    await client.start_notify(TX_NOTIFY_UUID, on_notify)
                    print(f"BLE bridge connected to {mac}", file=sys.stderr)
                    while client.is_connected:
                        try:
                            data = await asyncio.wait_for(tx_queue.get(), timeout=0.5)
                            await ble_write_chunks(client, data)
                        except asyncio.TimeoutError:
                            pass
            except Exception as exc:
                print(f"BLE disconnected ({exc}); retrying in 2 s...", file=sys.stderr)
                await asyncio.sleep(2.0)
    finally:
        if server:
            server.close()
        if pty_link and pty_link.is_symlink():
            pty_link.unlink()


def cmd_selftest():
    ax = encode_ax25("N0CALL-7", "APZTNC", ">test \xc0\xdb frame", ["WIDE1-1", "WIDE2-1"])
    k = kiss_encode(0x00, ax)
    chunks = chunk_bytes(k, BLE_CHUNK)
    assert all(1 <= len(c) <= BLE_CHUNK for c in chunks)
    dec = KissDecoder()
    got = []
    for c in chunks:
        got += dec.feed(c)
    assert got == [b"\x00" + ax], got
    tnc2 = decode_ax25_tnc2(got[0][1:])
    assert tnc2.startswith("N0CALL-7>APZTNC,WIDE1-1,WIDE2-1:>test "), tnc2
    print(f"bt_kiss selftest OK ({len(ax)} B AX.25 -> {len(k)} B KISS in {len(chunks)} BLE chunks)")


def main():
    ap = argparse.ArgumentParser(description="Wireless BLE KISS TNC tool & TCP/PTY bridge for AnyTone D878UV/UVII")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("scan", help="Scan for AnyTone BLE radios")
    p.add_argument("--timeout", type=float, default=6.0)

    p = sub.add_parser("listen", help="Print received AX.25/APRS frames over BLE")
    p.add_argument("--addr", help="Radio BLE MAC address")

    p = sub.add_parser("send", help="Send an AX.25 UI/APRS frame over BLE")
    p.add_argument("src"); p.add_argument("dst"); p.add_argument("info")
    p.add_argument("-p", "--path", default="")
    p.add_argument("--txdelay", type=int, default=None)
    p.add_argument("--addr", help="Radio BLE MAC address")

    p = sub.add_parser("bridge", help="Run BLE <-> KISS TCP / PTY bridge")
    p.add_argument("--addr", help="Radio BLE MAC address")
    p.add_argument("--tcp", default="127.0.0.1:8001", help="TCP listen addr:port ('' to disable)")
    p.add_argument("--pty", default="", help="Optional PTY symlink path (e.g. /tmp/ttyBTKISS)")

    p = sub.add_parser("exit", help="Send KISS EXIT over BLE to leave TNC mode")
    p.add_argument("--addr", help="Radio BLE MAC address")

    sub.add_parser("selftest", help="Offline protocol self-test")

    args = ap.parse_args()
    if args.cmd == "selftest":
        cmd_selftest()
        return
    fn = {"scan": cmd_scan, "listen": cmd_listen, "send": cmd_send, "bridge": cmd_bridge, "exit": cmd_exit}[args.cmd]
    try:
        asyncio.run(fn(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
