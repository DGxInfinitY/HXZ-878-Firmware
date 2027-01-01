/* tnc: KISS TNC over the USB serial port, on top of the aprs_rx demodulator (this file includes
 * aprs_rx/aprs_rx.c, so tnc and aprs_rx are either/or and tnc does everything aprs_rx does).
 *
 * Main menu, last row "TNC Mode: Off/On" (Enter toggles). Red "TNC" in the standby status row while on.
 * Mode (tnc_mode_apply, always in p3): entering turns dual watch off and makes the main channel analog
 * (RAM only, mode bits of cur_chan_rec[8]); leaving puts both back. The mode and the originals live
 * in radio_settings bytes the firmware never touches (S_FLAGS..S_HASH, inside the 0xF0 bytes
 * settings_save_nand stores), so TNC mode survives power cycles: at boot it comes back on and the
 * channel, reloaded from NAND with its own mode, is made analog again. While on:
 *   RX   the demod runs on every analog channel (not only "APRS Receive" ones); every CRC-checked
 *        frame goes to the host as C0 00 <body, escaped, no FCS> C0. The stock APRS hand-over is
 *        unchanged (APRS Receive channels only). With HW_APRS (APRS board) the frames are the board's:
 *        "APRS Receive" channels only, up to 245 bytes (aprs_rx_frame_len is a u8), cut at a 0x7E in the info.
 *   TX   KISS data frames (cmd 0, any port) are sent as AFSK1200 through the stock APRS TX path
 *        (rf_cmd_post(0x16) -> rf_tx_aprs_afsk -> aprs_tx_frame_prepare, where tnc_prepare puts our
 *        frame in place of the stock one) on the main side's frequency, after p-persistent
 *        CSMA on the analog squelch (KISS P, SlotTime and TXDELAY honoured; until the host sends a
 *        TXDELAY the preamble is the APRS setting). Only when the main side is a pure analog channel
 *        with TX == RX (no repeater offset; dual watch may have the RF elsewhere); otherwise dropped. Full-length AX.25 both ways, so connected mode (BBS, Winlink) works.
 *   USB  every non-debug OUT packet is KISS input; CPS programming doesn't work. The debug channel
 *        (exact D0/D1/D2 packets, served by the baseline before us) keeps working.
 *   Exit KISS SetHardware (cmd 6) with payload "EXIT": C0 06 45 58 49 54 C0. Return (0xFF) is
 *        ignored on purpose: apps send it when they close.
 *
 * Hooks (mod.py): usb_pc_link_step's re-arm (tnc_rx_arm: consumes the packet and re-arms only when
 * the decoder can take more, so the host is flow-controlled by NAKs while a frame waits for the
 * channel), task_p3's 10 ms loop (tnc_p3: KISS output in <= 63-byte packets, TX state machine),
 * aprs_tx_frame_prepare's frame build (tnc_prepare), menu_L1_show's item count (tnc_menu_count) and
 * menu_L1_enter's node change (tnc_menu_enter), and the main menu's two icon draws (tnc_icon: our row's
 * slot is erased SPI flash, so the icon comes from ICON below). */
#include "fw.h"

static void tnc_on_frame(const uint8_t *buf, uint32_t n);
#if !defined(HW_APRS) || !HW_APRS
static int tnc_demod_on(void);
#define MAXF 332u                           /* full AX.25: TXMAX body + FCS */
#define APRS_DEMOD_ON() tnc_demod_on()
#endif
#define APRS_ON_FRAME(buf, n) tnc_on_frame((const uint8_t *)(buf), (n))
#include "aprs_rx/aprs_rx.c"

#define FEND  0xC0u
#define FESC  0xDBu
#define TFEND 0xDCu
#define TFESC 0xDDu
#define TXMAX 330u                          /* AX.25 body: 7 addresses + ctl + pid + 256 info */
#define KEY_TIMEOUT  300u                   /* p3 loops (10 ms): rf task never built our frame */
#define SEND_TIMEOUT 3000u                  /* p3 loops: AFSK end never seen */
#define USB_WAIT     20u                    /* p3 loops to wait for the previous IN packet */
#define NROWS 16u
#define BOOT_LOOPS   100u                   /* p3 loops after boot before a saved TNC mode is restored */
#define BT_ON_SET    0xB1u                  /* radio_settings[0xB1]: Bluetooth enabled */
#define BT_CHUNK     20u                    /* BLE 4.1 ATT_MTU=23 -> 20 B max per AT+DATA=00, notify */
#define BT_PACE      3u                     /* p3 ticks (30 ms) between 20-byte BLE notifications */
#if defined(HW_APRS) && HW_APRS
#define BT_IN_SZ     256u                   /* UVII: room for 12+ rapid 20-byte BLE writes */
#else
#define BT_IN_SZ     64u                    /* UV: compact ring fits beside all other mods */
#endif

enum { T_IDLE, T_READY, T_KEYED, T_SENDING };
enum { K_HUNT, K_CMD, K_DATA, K_HW, K_PARAM, K_SKIP };

struct tnc {
    uint32_t magic;
    volatile uint8_t on;
    volatile uint8_t tstate;                /* T_*: written by p3, T_KEYED -> T_SENDING by the rf task */
    uint8_t  kin, kesc, kcmd, persist, slot, slotcnt;
    uint8_t  hwn, kph, usb_wait, txdelay;   /* txdelay: KISS units of 10 ms, 0 = APRS setting */
    uint8_t  saved_flags;
    volatile uint8_t req;                   /* mode change for p3: 1 = off, 2 = on (menu, kiss.py) */
    uint8_t  shown, booted;                 /* "TNC" drawn in the status row; boot sync done */
    uint8_t  hw[4];
    uint16_t tlen;                          /* KISS data bytes collected in txbuf */
    volatile uint16_t klen;                 /* frame in kraw for the host (body, no FCS), 0 = free */
    uint16_t kpos;
    uint16_t roff, rlen;                    /* undecoded rest of the OUT packet in pc_buf */
    uint32_t loops, t0, lfsr;
    uint32_t saved_freq, our_freq;
    uint32_t rx_frames, rx_drop, tx_frames, tx_drop;   /* statistics for the host (radio.py peek) */
    const char *items[NROWS];               /* main menu items + our row (list_items while shown) */
    uint8_t  txbuf[TXMAX];
    uint8_t  kraw[MAXF];
    uint32_t ostime;                        /* OSTime at the last p3 step: going backwards = reboot */
    uint8_t  my_vis, my_id;                 /* our visible row index & logical ID in the main menu */
    /* BLE KISS transport (ET12_AQQX service 0xFFE1: 0xFFE2 Notify / 0xFFE3 Write -> UART4 +DATA:00,) */
    uint8_t  usb_done, bt_done;             /* per-transport completion flags for current kraw[] frame */
    uint8_t  bt_kph, bt_pace;               /* BLE KISS outbound phase (0..2) and pacing countdown */
    uint8_t  bt_conn, bt_blink;             /* BLE peer connected flag; last painted status-bar state */
    uint16_t bt_kpos;                       /* BLE KISS outbound cursor in kraw[] */
    volatile uint16_t bt_in_head;           /* UART4 IRQ producer index into bt_in[] */
    volatile uint16_t bt_in_tail;           /* task_p3 consumer index into bt_in[] */
    uint8_t  bt_in[BT_IN_SZ];               /* IRQ-safe ring of raw KISS bytes from +DATA:00, */
};
#define TOFF ((sizeof(struct state) + 7u) & ~7u)
#define TN ((struct tnc *)(MOD_RAM + TOFF))
#define TMAGIC 0x31434E54u                  /* "TNC1" */
_Static_assert(TOFF + sizeof(struct tnc) + 4 <= MOD_RAM_SIZE, "struct tnc doesn't fit the RAM slice");

static const char LBL_OFF[] = "TNC Mode: Off";
static const char LBL_ON[]  = "TNC Mode: On";

static struct tnc *T(void)
{
    struct tnc *t = TN;
    if (t->magic != TMAGIC) {               /* first use after boot: the slice holds garbage */
        uint8_t *p = (uint8_t *)t;
        for (uint32_t i = 0; i < sizeof(*t); i++)
            p[i] = 0;
        t->persist = 63;                    /* KISS defaults */
        t->slot = 10;
        t->lfsr = 0x2545F491u;
        t->magic = TMAGIC;
    }
    return t;
}

#if !HW_APRS
static int tnc_demod_on(void)
{
    return aprs_channel() || (T()->on && !chan_is_digital());
}
#endif

static int bt_active(void)
{
    return bt_module_ok == 1u && radio_settings[BT_ON_SET] != 0u;
}

static void tnc_on_frame(const uint8_t *buf, uint32_t n)       /* p14 */
{
    struct tnc *t = T();
    if (!t->on || n < 3)
        return;
    int want_usb = usb_dev_state == 3;
    int want_bt  = bt_active();
    if (t->klen || (!want_usb && !want_bt)) {
        t->rx_drop++;
        return;
    }
    n -= 2;                                 /* KISS carries no FCS */
    for (uint32_t i = 0; i < n; i++)
        t->kraw[i] = buf[i];
    t->kpos = 0;
    t->kph = 0;
    t->usb_done = want_usb ? 0u : 1u;
    t->bt_kpos = 0;
    t->bt_kph = 0;
    t->bt_done = want_bt ? 0u : 1u;
    t->rx_frames++;
    t->klen = (uint16_t)n;                  /* hand-over to p3: written last */
}

/* radio_settings bytes no firmware code reads or writes (CPS map: blank), stored and loaded with
 * the rest of the settings page. */
#define S_FLAGS 0x54u                       /* 0 = TNC off; else F_SET | F_ON | F_DW | F_MODE | mode << 3 */
#define S_DW    0x55u                       /* dual watch (radio_settings[0x2D]) before TNC mode */
#define S_HASH  0x56u                       /* fingerprint of the main channel record TNC made analog */
#define F_SET   0x80u
#define F_ON    0x01u
#define F_DW    0x02u                       /* S_DW holds a value to restore */
#define F_MODE  0x04u                       /* the channel's mode bits ((flags >> 3) & 3) to restore */
#define DW      0x2Du

static uint32_t rec_hash(const uint8_t *r)  /* RX/TX freq + record bytes after the mode byte */
{
    uint32_t h = 0x5A;
    for (uint32_t i = 0; i < 16; i++)
        if (i != 8)
            h = ((h << 1) | (h >> 7)) ^ r[i];
    return h & 0xFFu;
}

static void decoder_reset(struct tnc *t)
{
    t->kin = K_HUNT;
    t->rlen = 0;
    t->bt_in_tail = t->bt_in_head;
    if (t->tstate == T_READY)
        t->tstate = T_IDLE;
    t->usb_done = 1u;
    t->bt_done = 1u;
    t->klen = 0;
}

static void retune(void)
{
    sides_reload_freqs();                   /* rf_side = main, freqs from the (changed) records */
    chan_apply();
    rf_cmd_post(1);                         /* re-enter RX: aprs_sigdec re-decides whether the demod runs */
    app_event_post(0xFFFFFFFFu);
}

/* p3 only. on: from settings (boot) or a request; save = persist the settings page. */
static void tnc_mode_apply(struct tnc *t, uint32_t on, uint32_t boot)
{
    volatile uint8_t *st = radio_settings;
    uint8_t *rec = cur_chan_rec;
    uint32_t f = st[S_FLAGS];
    decoder_reset(t);
    if (on) {
        if (!(f & F_SET)) {                 /* entering: remember what we change */
            f = F_SET | F_ON | F_DW;
            st[S_DW] = st[DW];
            if (rec && (rec[8] & 3u)) {
                f |= F_MODE | ((rec[8] & 3u) << 3);
                st[S_HASH] = (uint8_t)rec_hash(rec);
            }
        }
        st[DW] = 0;
        if ((f & F_MODE) && rec && rec_hash(rec) == st[S_HASH])
            rec[8] &= (uint8_t)~3u;
        st[S_FLAGS] = (uint8_t)f;
        t->on = 1;
        if (!boot)
            settings_save_nand();
    } else {
        if ((f & F_DW) && st[DW] == 0)      /* dual watch: unless switched back on by hand meanwhile */
            st[DW] = st[S_DW];
        uint32_t m = (f & F_MODE) && rec && rec_hash(rec) == st[S_HASH] && !(rec[8] & 3u);
        if (m)
            rec[8] |= (uint8_t)((f >> 3) & 3u);
        st[S_FLAGS] = 0;
        t->on = 0;
        settings_save_nand();
        if (m)
            chan_rec_save_current();        /* in case a save during TNC mode stored the analog copy */
    }
    retune();
}

static void row_label(struct tnc *t)
{
    const char *l = (t->req ? t->req == 2 : t->on) ? LBL_ON : LBL_OFF;
    uint32_t id = t->my_id ? t->my_id : 12u;
    if (id < NROWS) {
        t->items[id] = l;
        if ((uintptr_t)list_items >= 0x20000000u && list_items != t->items) {
            const char *cur = list_items[id];
            if (cur == LBL_OFF || cur == LBL_ON)
                ((const char **)list_items)[id] = l;
        }
    }
}

/* Feed KISS bytes; stops right after a complete data frame (the frame then owns txbuf until sent). */
static uint32_t kiss_feed(struct tnc *t, const volatile uint8_t *p, uint32_t n)
{
    for (uint32_t i = 0; i < n; i++) {
        uint32_t b = p[i];
        if (b == FEND) {
            uint32_t k = t->kin;
            t->kin = K_CMD;
            if (k == K_DATA && t->tlen >= MINF - 2) {
                t->tstate = T_READY;
                t->slotcnt = 0;
                return i + 1;
            }
            if (k == K_HW && t->hwn == 4 && t->hw[0] == 'E' && t->hw[1] == 'X' && t->hw[2] == 'I' && t->hw[3] == 'T') {
                tnc_mode_apply(t, 0, 0);
                return n;
            }
            continue;
        }
        if (t->kin == K_HUNT || t->kin == K_SKIP)
            continue;
        if (t->kin == K_CMD) {
            uint32_t c = b & 15u;
            t->kcmd = (uint8_t)c;
            t->kin = c == 0 ? K_DATA : c == 6 ? K_HW : (c >= 1 && c <= 3) ? K_PARAM : K_SKIP;
            t->tlen = 0; t->hwn = 0; t->kesc = 0;
            continue;
        }
        if (b == FESC) {
            t->kesc = 1;
            continue;
        }
        if (t->kesc) {
            t->kesc = 0;
            b = b == TFEND ? FEND : b == TFESC ? FESC : b;
        }
        if (t->kin == K_DATA) {
            if (t->tlen >= TXMAX) {          /* too long for AX.25: drop the frame */
                t->kin = K_SKIP;
                t->tx_drop++;
            } else {
                t->txbuf[t->tlen++] = (uint8_t)b;
            }
        } else if (t->kin == K_HW) {
            if (t->hwn < 4)
                t->hw[t->hwn] = (uint8_t)b;
            if (t->hwn < 255)
                t->hwn++;
        } else {                             /* K_PARAM */
            if (t->kcmd == 1)
                t->txdelay = (uint8_t)b;
            else if (t->kcmd == 2)
                t->persist = (uint8_t)b;
            else
                t->slot = (uint8_t)b;
            t->kin = K_SKIP;
        }
    }
    return n;
}

static void drain(struct tnc *t)
{
    while (t->rlen && t->on && t->tstate == T_IDLE) {
        uint32_t k = kiss_feed(t, pc_buf + t->roff, t->rlen);
        if (!t->on) {                        /* EXIT: the rest of the packet goes nowhere */
            t->rlen = 0;
            break;
        }
        t->roff = (uint16_t)(t->roff + k);
        t->rlen = (uint16_t)(t->rlen - k);
    }
}

/* usb_pc_link_step, OUT transfer complete: replaces usb_cdc_rx_arm (p3, never during TX). */
void tnc_rx_arm(void *h)
{
    struct tnc *t = T();
    if (!t->on) {
        usb_cdc_rx_arm(h);
        return;
    }
    uint32_t n = usb_rx_pending_len & 0xFFFFu;
    if (n) {
        usb_rx_pending_len = 0;             /* stock usb_pc_link_step then returns without a dispatch */
        powersave_hold = powersave_active ? 0 : 500;
        t->roff = 0;
        t->rlen = (uint16_t)(n > 64 ? 64 : n);
    }
    drain(t);
    if (!t->rlen || !t->on)
        usb_cdc_rx_arm(h);                  /* else: the host waits (NAK) until the frame is sent */
}

static void kiss_out(struct tnc *t)
{
    uint32_t n = t->klen;
    if (!n || t->usb_done)
        return;
    if (usb_dev_state != 3) {
        t->usb_done = 1u;
        return;
    }
    if (!usb_tx_done && ++t->usb_wait < USB_WAIT)
        return;
    t->usb_wait = 0;
    uint8_t c[64];
    uint32_t k = 0, done = 0;
    if (t->kph == 0) {
        c[k++] = FEND; c[k++] = 0; t->kph = 1; t->kpos = 0;
    }
    while (t->kph == 1 && k < 62) {
        uint32_t b = t->kraw[t->kpos++];
        if (b == FEND) { c[k++] = FESC; c[k++] = TFEND; }
        else if (b == FESC) { c[k++] = FESC; c[k++] = TFESC; }
        else c[k++] = (uint8_t)b;
        if (t->kpos >= n)
            t->kph = 2;
    }
    if (t->kph == 2 && k < 63) {
        c[k++] = FEND;
        done = 1;
    }
    usb_tx_done = 0;
    usb_tx_len = k;                         /* < 64: no ZLP; usb_cdc_in_done sets usb_tx_done */
    usb_ep_tx_start(usb_cdc_handle, 0x81, c, k);
    if (done) {
        t->kph = 0;
        t->usb_done = 1u;
    }
}

/* BLE KISS outbound (p3): stream kraw[] in <=20-byte AT+DATA=00,<len>\r\n<raw> bursts over UART4. */
static void bt_kiss_out(struct tnc *t)
{
    uint32_t n = t->klen;
    if (!n || t->bt_done)
        return;
    if (!bt_active()) {
        t->bt_done = 1u;
        return;
    }
    if (t->bt_pace) {
        t->bt_pace--;
        return;
    }
    uint8_t c[BT_CHUNK];
    uint32_t k = 0, done = 0;
    if (t->bt_kph == 0) {
        c[k++] = FEND; c[k++] = 0; t->bt_kph = 1; t->bt_kpos = 0;
    }
    while (t->bt_kph == 1 && k + 2u <= BT_CHUNK) {
        uint32_t b = t->kraw[t->bt_kpos++];
        if (b == FEND) { c[k++] = FESC; c[k++] = TFEND; }
        else if (b == FESC) { c[k++] = FESC; c[k++] = TFESC; }
        else c[k++] = (uint8_t)b;
        if (t->bt_kpos >= n)
            t->bt_kph = 2;
    }
    if (t->bt_kph == 2 && k < BT_CHUNK) {
        c[k++] = FEND;
        done = 1;
    }
    if (k) {
        void *sem = bt_uart4_tx_sem;
        uint8_t err = 0;
        if (sem)
            OSSemPend(sem, 20, &err);
        if (err == 0) {
            static const char pfx[] = "AT+DATA=00,";
            for (uint32_t i = 0; i < 11u; i++)
                uart4_send_byte((uint8_t)pfx[i]);
            uart4_send_byte('0' + k / 10u);
            uart4_send_byte('0' + k % 10u);
            uart4_send_byte('\r');
            uart4_send_byte('\n');
            for (uint32_t i = 0; i < k; i++)
                uart4_send_byte(c[i]);
            if (sem)
                OSSemPost(sem);
            t->bt_pace = BT_PACE;
        } else {
            return;                         /* UART4 busy: retry next p3 tick without losing bytes */
        }
    }
    if (done) {
        t->bt_kph = 0;
        t->bt_done = 1u;
    }
}

/* Drain raw KISS bytes pushed by tnc_bt_rx() from UART4 IRQ into bt_in[]. Runs in task_p3. */
static void bt_drain(struct tnc *t)
{
    while (t->bt_in_tail != t->bt_in_head && t->on && t->tstate == T_IDLE) {
        uint32_t tail = t->bt_in_tail & (BT_IN_SZ - 1u);
        uint32_t head = t->bt_in_head & (BT_IN_SZ - 1u);
        uint32_t avail = head > tail ? head - tail : BT_IN_SZ - tail;
        powersave_hold = powersave_active ? 0 : 500;
        uint32_t k = kiss_feed(t, t->bt_in + tail, avail);
        t->bt_in_tail = (uint16_t)(t->bt_in_tail + k);
        if (!t->on) {
            t->bt_in_tail = t->bt_in_head;
            break;
        }
    }
}

/* Chained UART4 RX hook (IRQ context: bt_rx_line_at_byte -> bt_parse_at_response):
 * Tracks BT/BLE connect/disconnect lines (+CONN / +DISC / +BTOFF / +READY) and, when TNC mode is on
 * and a complete "+DATA:00,<len>\r\n<payload>" arrives from BLE 0xFFE3, copies the raw binary bytes
 * into bt_in[] for task_p3, then lets stock clean up bt_rxbuf. */
static int bt_pfx(const char *p, uint32_t plen, uint32_t len)
{
    if (len < plen)
        return 0;
    for (uint32_t i = 0; i < plen; i++)
        if (bt_rxbuf[i] != (uint8_t)p[i])
            return 0;
    return 1;
}

void tnc_next_bt_rx(void);
void tnc_bt_rx(void)
{
    struct tnc *t = TN;
    if (t->magic == TMAGIC) {
        uint32_t len = bt_rx_len;
        if (bt_pfx("+CONN", 5u, len)) {
            t->bt_conn = 1u;
        } else if (bt_pfx("+DISC", 5u, len) || bt_pfx("+BTOFF", 6u, len) || bt_pfx("+READY", 6u, len)) {
            t->bt_conn = 0u;
        } else if (t->on && bt_pfx("+DATA:00,", 9u, len) && len >= 12u) {
            t->bt_conn = 1u;
            uint32_t pos = 9u, dlen = 0u;
            while (pos < len && bt_rxbuf[pos] >= '0' && bt_rxbuf[pos] <= '9')
                dlen = dlen * 10u + (uint32_t)(bt_rxbuf[pos++] - '0');
            if (pos > 9u && pos + 2u <= len && bt_rxbuf[pos] == '\r' && bt_rxbuf[pos + 1u] == '\n') {
                uint32_t start = pos + 2u;
                if (start + dlen <= len) {
                    uint16_t h = t->bt_in_head;
                    uint16_t tail = t->bt_in_tail;
                    for (uint32_t i = 0; i < dlen; i++) {
                        if ((uint16_t)(h - tail) >= BT_IN_SZ)
                            break;
                        t->bt_in[h & (BT_IN_SZ - 1u)] = bt_rxbuf[start + i];
                        h++;
                    }
                    t->bt_in_head = h;
                }
            }
        }
    }
    tnc_next_bt_rx();
}

static uint32_t rnd(struct tnc *t)
{
    uint32_t x = t->lfsr ^ adc_pc0_rx_audio;
    x ^= x << 13; x ^= x >> 17; x ^= x << 5;
    t->lfsr = x;
    return x & 0xFFu;
}

static void tx_step(struct tnc *t)
{
    switch (t->tstate) {
    case T_READY:
        if (!t->on) {
            t->tstate = T_IDLE;
            return;
        }
        if (!cur_chan_rec || (cur_chan_rec[8] & 3) != 0 || tx_freq_a != rx_freq_a || !tx_freq_a) {
            t->tx_drop++;
            t->tstate = T_IDLE;
            return;
        }
        if (rf_tx_active || sig_seq_state || ana_sq_open) {   /* busy: start over when it clears */
            t->slotcnt = 0;
            return;
        }
        if (t->slotcnt) {                    /* waiting out a slot */
            t->slotcnt--;
            return;
        }
        if (rnd(t) > t->persist) {
            t->slotcnt = t->slot ? t->slot : 1;
            return;
        }
        t->saved_freq = aprs_tx_freq_10hz;
        t->our_freq = tx_freq_a;
        aprs_tx_freq_10hz = t->our_freq;
        t->saved_flags = aprs_preamble_flags;
        if (t->txdelay) {                    /* one flag = 8 bits at 1200 Bd = 6.67 ms */
            uint32_t f = (t->txdelay * 3u + 1u) / 2u;
            aprs_preamble_flags = (uint8_t)(f < 2 ? 2 : f > 255 ? 255 : f);
        }
        aprs_tx_restore_after = 1;           /* afsk end: rf_cmd_post(1), back to RX */
        t->t0 = t->loops;
        t->tstate = T_KEYED;
        rf_cmd_post(0x16);
        return;
    case T_KEYED:
    case T_SENDING:
        if (t->tstate == T_SENDING ? sig_seq_state == 0 || t->loops - t->t0 > SEND_TIMEOUT
                                   : t->loops - t->t0 > KEY_TIMEOUT) {
            if (t->tstate == T_KEYED)
                t->tx_drop++;
            if (aprs_tx_freq_10hz == t->our_freq)
                aprs_tx_freq_10hz = t->saved_freq;
            aprs_preamble_flags = t->saved_flags;
            t->tstate = T_IDLE;
        }
        return;
    default:
        return;
    }
}

/* task_p3 loop, every 10 ms (and on every USB OUT packet), in place of its radio_quiesce_for_pc call. */
void tnc_p3(void)
{
    struct tnc *t = T();
    t->loops++;
    if (OSTime < t->ostime) {               /* warm reset: RAM (and this state) survived, the radio didn't */
        t->booted = 0;
        t->on = 0;
        t->req = 0;
        t->tstate = T_IDLE;
        decoder_reset(t);
        t->loops = 0;
    }
    t->ostime = OSTime;
    if (!t->booted && t->loops > BOOT_LOOPS) {   /* settings and channel records are loaded by now */
        t->booted = 1;
        if ((radio_settings[S_FLAGS] & (F_SET | F_ON)) == (F_SET | F_ON))
            tnc_mode_apply(t, 1, 1);
    }
    if (t->req) {
        uint32_t want = t->req == 2;
        t->req = 0;
        if (want != t->on)
            tnc_mode_apply(t, want, 0);
    }
    if (!bt_active())
        t->bt_conn = 0u;
    if (t->on && screen_id < 0x0D) {
        uint8_t st = !bt_active() ? 1u : t->bt_conn ? 2u : (uint8_t)(3u + ((OSTime / 120u) & 1u));
        if (st != t->bt_blink) {
            t->bt_blink = st;
            app_event_post(1u);             /* status-row-only redraw for BT state / waiting blink */
        }
    } else {
        t->bt_blink = 0u;
    }
    bt_drain(t);
    kiss_out(t);
    bt_kiss_out(t);
    if (t->klen && t->usb_done && t->bt_done)
        t->klen = 0;
    tx_step(t);
    radio_quiesce_for_pc();
}

/* aprs_tx_frame_prepare (rf task, from rf_tx_aprs_afsk): our frame instead of the stock one. */
void tnc_prepare(void)
{
    struct tnc *t = T();
    if (t->tstate != T_KEYED) {
        aprs_build_tx_frame();
        return;
    }
    uint32_t n = t->tlen;
    uint16_t c = 0xFFFF;
    aprs_tx_frame[0] = 0x7E;
    for (uint32_t i = 0; i < n; i++) {
        aprs_tx_frame[1 + i] = t->txbuf[i];
        c = crc_byte(c, t->txbuf[i]);
    }
    c = (uint16_t)~c;
    aprs_tx_frame[1 + n] = (uint8_t)c;
    aprs_tx_frame[2 + n] = (uint8_t)(c >> 8);
    aprs_tx_frame[3 + n] = 0x7E;
    aprs_tx_frame_len = (uint16_t)(n + 4);
    t->tx_frames++;
    t->t0 = t->loops;
    t->tstate = T_SENDING;
}

/* chained menu hooks: next mod on the same site, or the stock function */
uint32_t tnc_next_menu_count(uint32_t n);
void     tnc_next_menu_enter(uint32_t node, uint32_t redraw);
uint32_t tnc_next_icon(int x0, int y, int w, int h, int ix, int iy, uint32_t addr);

static int is_our_menu(struct tnc *t)
{
    uint32_t id = t->my_id;
    if (id < 12u || id >= NROWS || (uintptr_t)list_items < 0x20000000u)
        return 0;
    const char *p = list_items[id];
    return p == LBL_OFF || p == LBL_ON;
}

/* menu_L1_show: list_count = menu_top_hide_count(n) -> one more row, at the logical ID the stock
 * visible->ID map gives the row after the last visible one; list_items -> our copy with that row. */
uint32_t tnc_menu_count(uint32_t n)
{
    uint32_t c = tnc_next_menu_count(n);
    struct tnc *t = T();
    uint32_t id = menu_top_vis_to_id(c);
    if (n > 12 || id < n || id >= NROWS)
        return c;
    for (uint32_t i = 0; i < id; i++)
        t->items[i] = list_items[i];
    t->my_vis = (uint8_t)c;
    t->my_id  = (uint8_t)id;
    row_label(t);
    list_items = t->items;
    return c + 1;
}

/* menu_L1_enter: menu_goto_node(7, 1) unless the cursor is on our row, which toggles TNC mode. */
void tnc_menu_enter(uint32_t node, uint32_t redraw)
{
    struct tnc *t = T();
    if (!is_our_menu(t) || list_cursor != t->my_vis) {
        tnc_next_menu_enter(node, redraw);
        return;
    }
    t->req = t->on ? 1 : 2;                 /* p3 applies it within 10 ms */
    row_label(t);
    app_event_post(0x607E5);                /* what menu_L1_show posts for an in-place redraw */
}

/* 16x16 menu icon: packet modem with antenna. Colors RGB565; '.' = the row background. */
static const char ICON[16][17] = {
    "................", "...c.......c....", "..c..c.a.c..c...", ".c..c..a..c..c..",
    ".c..c..a..c..c..", ".c..c..a..c..c..", "..c..c.a.c..c...", "...c...a...c....",
    ".......a........", ".LLLLLLLLLLLLLL.", ".LDDDDDDDDDDDDL.", ".LDgDyDrDDkkkDL.",
    ".LDDDDDDDDDDDDL.", ".LLLLLLLLLLLLLL.", "..LL........LL..", "................",
};

static uint32_t icon_px(char ch, uint32_t bg)
{
    switch (ch) {
    case 'c': return 0x4F7A;
    case 'a': return 0xE71C;
    case 'L': return 0xAD55;
    case 'D': return 0x2945;
    case 'g': return 0x07E0;
    case 'y': return 0xFFE0;
    case 'r': return 0xF800;
    case 'k': return 0x8410;
    default:  return bg;
    }
}

static void lcd_byte(uint32_t b)
{
    lcd_bus_put_byte(b);
    GPIO_ResetBits(GPIOB, 0x2000);          /* WR strobe, as lcd_blit_spi16 */
    GPIO_SetBits(GPIOB, 0x2000);
}

/* renderer, top menu row icon (selected / unselected call): stock draw, then ours over our row's slot */
uint32_t tnc_icon(int x0, int y, int w, int h, int ix, int iy, uint32_t addr)
{
    uint32_t r = tnc_next_icon(x0, y, w, h, ix, iy, addr);
    struct tnc *t = T();
    uint32_t off = addr - 0x1A0000u;
    uint32_t want_slot = (uint32_t)(t->my_id - 1u) + (menu_icon_shift ? 1u : 0u);
    if (!is_our_menu(t) || off >= 0x4000u || ((off & 0x1FFFu) >> 9) != want_slot)
        return r;
    uint32_t bg = (off & 0x2000u) ? 0x0254u : 0x0000u;    /* stock icons' baked-in row backgrounds */
    lcd_set_window((uint32_t)ix, (uint32_t)iy, (uint32_t)ix + 15u, (uint32_t)iy + 15u);
    lcd_write_cmd(0x2C);
    for (uint32_t x = 0; x < 16; x++) {     /* column-major, like the SPI icons */
        GPIO_ResetBits(GPIOB, 0x1000);      /* CS */
        GPIO_SetBits(GPIOB, 0x400);         /* RS = data */
        for (uint32_t yy = 0; yy < 16; yy++) {
            uint32_t c = icon_px(ICON[yy][x], bg);
            lcd_byte(c >> 8);
            lcd_byte(c & 0xFFu);
        }
        GPIO_SetBits(GPIOB, 0x1000);
    }
    return r;
}

/* paint_standby -> status_bar_paint: clear the full BT/P icon area (x 0x56..0x76, y 0..13) cleanly
 * so no blue BT/P icon slivers poke out behind "TNC". Color encodes BT/BLE status:
 *   - BT off:              solid red   (0xF800)
 *   - BT on, waiting:      flashing blue (0x05FF / blank every ~0.6 s)
 *   - BT on, connected:    solid blue  (0x05FF) */
#define LBL_X0  0x56u
#define LBL_X1  0x76u
#define LBL_TX  0x58u
#define LBL_TW  24
#define C_RED   0xF800u
#define C_BLUE  0x05FFu
void tnc_status_bar(void)
{
    struct tnc *t = T();
    if (screen_id < 0x0D && !t->on && t->shown) {
        lcd_fill_rect_rounded(LBL_X0, 0, LBL_X1, 13, 0);
        disp_dirty_bits |= 0xFFFFu;         /* force stock status_bar_paint to redraw BT/P icons cleanly */
        t->shown = 0;
    }
    status_bar_paint();
    if (screen_id >= 0x0D)
        return;
    if (t->on) {
        lcd_fill_rect_rounded(LBL_X0, 0, LBL_X1, 13, 0);   /* wipe underlying BT/P icons completely */
        int bt = bt_active();
        int show_txt = !bt || t->bt_conn || (((OSTime / 120u) & 1u) == 0u);
        if (show_txt) {
            uint16_t fg = ui_fg_color, bg = ui_bg_color;
            ui_fg_color = bt ? C_BLUE : C_RED;
            ui_bg_color = 0;
            lcd_draw_text(LBL_TX, 2, LBL_TW, 9, 10, "TNC", 0, 0xFF);
            ui_fg_color = fg;
            ui_bg_color = bg;
        }
        t->shown = 1;
    }
}
