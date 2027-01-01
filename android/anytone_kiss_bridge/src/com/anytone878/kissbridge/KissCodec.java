package com.anytone878.kissbridge;

import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/**
 * Standard KISS framing + AX.25 TNC2 pretty-printer matching tools/bt_kiss.py and tnc v2.
 */
public final class KissCodec {
    public static final int FEND  = 0xC0;
    public static final int FESC  = 0xDB;
    public static final int TFEND = 0xDC;
    public static final int TFESC = 0xDD;

    private KissCodec() {}

    public static byte[] encode(int cmd, byte[] body) {
        ByteArrayOutputStream out = new ByteArrayOutputStream(body.length + 16);
        out.write(FEND);
        out.write(cmd & 0xFF);
        for (byte raw : body) {
            int b = raw & 0xFF;
            if (b == FEND) {
                out.write(FESC);
                out.write(TFEND);
            } else if (b == FESC) {
                out.write(FESC);
                out.write(TFESC);
            } else {
                out.write(b);
            }
        }
        out.write(FEND);
        return out.toByteArray();
    }

    public static final class Decoder {
        private ByteArrayOutputStream buf = null;
        private boolean esc = false;

        public synchronized List<byte[]> feed(byte[] data, int off, int len) {
            List<byte[]> frames = new ArrayList<>();
            for (int i = off; i < off + len; i++) {
                int b = data[i] & 0xFF;
                if (b == FEND) {
                    if (buf != null && buf.size() > 0) {
                        frames.add(buf.toByteArray());
                    }
                    buf = new ByteArrayOutputStream();
                    esc = false;
                } else if (buf == null) {
                    continue;
                } else if (b == FESC) {
                    esc = true;
                } else {
                    if (esc) {
                        if (b == TFEND) b = FEND;
                        else if (b == TFESC) b = FESC;
                        esc = false;
                    }
                    if (buf.size() < 1024) {
                        buf.write(b);
                    }
                }
            }
            return frames;
        }
    }

    private static String decodeCall(byte[] f, int off) {
        StringBuilder sb = new StringBuilder(9);
        for (int i = 0; i < 6; i++) {
            int c = (f[off + i] & 0xFF) >> 1;
            if (c != ' ' && c >= 32 && c < 127) {
                sb.append((char) c);
            }
        }
        int ssid = ((f[off + 6] & 0xFF) >> 1) & 0x0F;
        if (ssid != 0) {
            sb.append('-').append(ssid);
        }
        return sb.toString();
    }

    public static String decodeAx25Tnc2(byte[] frame, int off, int len) {
        if (len < 16) {
            return hex(frame, off, len);
        }
        List<String> addrs = new ArrayList<>();
        int pos = off;
        int end = off + len;
        while (pos + 7 <= end && addrs.size() < 10) {
            addrs.add(decodeCall(frame, pos));
            boolean last = (frame[pos + 6] & 1) != 0;
            pos += 7;
            if (last) break;
        }
        if (addrs.size() < 2 || pos + 1 > end) {
            return hex(frame, off, len);
        }
        int ctl = frame[pos] & 0xFF;
        int infoStart = pos + 1;
        // UI (0x03) or I-frames (bit0 == 0) include a PID byte before info
        boolean hasPid = (ctl == 0x03) || ((ctl & 0x01) == 0);
        if (hasPid && infoStart < end) {
            infoStart++;
        }
        StringBuilder sb = new StringBuilder();
        sb.append(addrs.get(1)).append('>').append(addrs.get(0));
        for (int i = 2; i < addrs.size(); i++) {
            sb.append(',').append(addrs.get(i));
        }
        sb.append(':');
        if (ctl == 0x03) {
            if (infoStart < end) {
                String info = new String(frame, infoStart, end - infoStart, StandardCharsets.ISO_8859_1);
                sb.append(sanitize(info));
            }
        } else {
            sb.append(String.format("[AX25 ctl=%02X len=%d] ", ctl, Math.max(0, end - infoStart)));
            if (infoStart < end) {
                String info = new String(frame, infoStart, Math.min(80, end - infoStart), StandardCharsets.ISO_8859_1);
                sb.append(sanitize(info));
            }
        }
        return sb.toString();
    }

    private static String sanitize(String s) {
        StringBuilder out = new StringBuilder(s.length());
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            out.append((c >= 32 && c < 127) ? c : '.');
        }
        return out.toString();
    }

    public static String hex(byte[] data, int off, int len) {
        StringBuilder sb = new StringBuilder(len * 3);
        int lim = Math.min(len, 48);
        for (int i = 0; i < lim; i++) {
            if (i > 0) sb.append(' ');
            sb.append(String.format("%02X", data[off + i] & 0xFF));
        }
        if (len > lim) sb.append("...");
        return sb.toString();
    }
}
