/* sat: SGP4 Satellite Tracker & Doppler Controller for AT-D878UV / D878UVII V4.00.
 *
 * Main menu row "Satellite" (with 16x16 dish icon, chains cleanly with tnc).
 * Reads pre-parsed binary SAT2 orbital records from the unused SPI NAND A/B block 0x02EC0000
 * (uploaded by tools/sat_update.py), predicts passes over the next 24 hours using full near-Earth
 * Vallado SGP4 (sat_sgp4.h), and provides a live polar sky radar + Doppler RX/TX tracker on the
 * 160x128 LCD (screen_id 0x22, chains cleanly with scope and snake).
 *
 * Controls:
 *   Pass list:   Knob / Up / Down = scroll, Menu = track selected bird, P1 = rescan passes, Exit = leave
 *   Live track:  Knob / Up / Down = fine-tune offset (+/-500 Hz), * = cycle TX power (Lo/Mi/Hi/Turbo),
 *                P1 = toggle Arm CTCSS (e.g. SO-50 74.4 Hz), P2 = send APRS TX beacon (if configured),
 *                PTT = transmit on live Doppler uplink + CTCSS, Exit = back to pass list (restores RF). */
#include "fw.h"
#include "sat/sat_sgp4.h"

#define SAT_SCREEN     0x22u
#define SAT_MAGIC_RAM  0x4D544153u         /* "SATM" */
#define NROWS          16u
#define SAT_LIST_MAX   10u
#define VISIBLE_ROWS   6u

#define ACT_OFF        0u
#define ACT_LIST       1u
#define ACT_TRACK      2u

#define D_FULL         1u
#define D_DATA         2u
#define POST_BIT       0x40000000u         /* app_event_post bit (same convention as scope/snake) */

/* Key codes (docs/ui.md) */
#define K_STAR         0x0Bu
#define K_MENU         0x0Du
#define K_EXIT         0x0Eu
#define K_UP           0x0Fu
#define K_DOWN         0x10u
#define K_CW           0x11u
#define K_CCW          0x12u
#define K_P1           0x13u
#define K_P2           0x14u

/* RGB565 colors */
#define C_BLACK        0x0000u
#define C_WHITE        0xFFFFu
#define C_GRAY         0x8410u
#define C_DGRAY        0x2945u
#define C_BLUE         0x0254u
#define C_CYAN         0x07FFu
#define C_DCYAN        0x03EFu
#define C_GREEN        0x07E0u
#define C_YELLOW       0xFFE0u
#define C_ORANGE       0xFD20u
#define C_RED          0xF800u

/* Standard 50-tone CTCSS table (0.1 Hz units -> AnyTone 1-based tone index) */
static const uint16_t CTCSS_TAB[50] = {
     670,  693,  719,  744,  770,  797,  825,  854,  885,  915,
     948,  974, 1000, 1035, 1072, 1109, 1148, 1188, 1230, 1273,
    1318, 1365, 1413, 1462, 1514, 1567, 1598, 1622, 1655, 1679,
    1713, 1738, 1773, 1799, 1835, 1862, 1899, 1928, 1966, 1995,
    2035, 2065, 2107, 2181, 2257, 2291, 2336, 2418, 2503, 2541
};

struct sat_list_item {
    uint8_t  idx;
    uint8_t  live;
    int16_t  max_el;
    uint32_t aos;
    uint32_t los;
    char     name[8];
};

struct sat_rf_meta {
    char     name[12];
    uint32_t rx_freq_10hz;
    uint32_t tx_freq_10hz;
    uint32_t aprs_freq_10hz;
    uint16_t rx_ctcss_10hz;
    uint16_t tx_ctcss_10hz;
    uint16_t arm_ctcss_10hz;
    uint8_t  flags;
    uint8_t  default_pwr;
};

struct sat_state {
    uint32_t magic;
    volatile uint8_t active;               /* ACT_OFF / ACT_LIST / ACT_TRACK */
    volatile uint8_t dirty;                /* D_FULL | D_DATA */
    uint8_t  my_vis, my_id;                /* main menu row indices */
    uint8_t  prev_dw, prev_ps;
    uint8_t  rf_saved;
    uint8_t  has_db;
    uint8_t  sat_count;
    uint8_t  list_len;
    uint8_t  cursor, top;
    uint8_t  pwr;                          /* 0=Lo 1=Mi 2=Hi 3=Turbo */
    uint8_t  arm_on;
    uint8_t  obs_gps;
    uint8_t  need_scan;
    uint8_t  scan_idx;                     /* incremental pass-scan cursor (1 sat per p14 tick) */
    uint8_t  min_el_deg;
    uint8_t  deadband_10hz;
    int16_t  fine_10hz;                    /* +/-500 Hz manual fine-tune offset */
    uint32_t nand_blk;
    uint32_t last_s;
    uint32_t tuned_rx, tuned_tx;
    double   obs_lat, obs_lon, obs_alt;
    struct sat_list_item list[SAT_LIST_MAX];
    struct sat_rf_meta cur_rec;
    union {
        struct sgp4_ctx cur_ctx;           /* only used while ACT_TRACK */
        const char *items[NROWS];          /* only used in Main Menu (ACT_OFF) */
    };
    struct sat_pass cur_pass;
    struct sat_look cur_look;
    uint8_t  saved_rec[16];                /* only cur_chan_rec[0..15] is ever modified */
};
#define S ((struct sat_state *)MOD_RAM)
_Static_assert(sizeof(struct sat_state) <= MOD_RAM_SIZE, "struct sat_state doesn't fit MOD_RAM");

static const char LBL_SAT[] = "Satellite";

/* Chained hooks (modbuild.py resolves to previous mod or stock firmware function) */
uint32_t sat_next_menu_count(uint32_t n);
void     sat_next_menu_enter(uint32_t node, uint32_t redraw);
uint32_t sat_next_icon(int x0, int y, int w, int h, int ix, int iy, uint32_t addr);
void     sat_next_key(void);
void     sat_next_ptt(void);
void     sat_next_render(void);
void     sat_next_p14(void);

static struct sat_state *ST(void)
{
    struct sat_state *s = S;
    if (s->magic != SAT_MAGIC_RAM) {
        uint8_t *p = (uint8_t *)s;
        for (uint32_t i = 0; i < sizeof(*s); i++)
            p[i] = 0;
        s->magic = SAT_MAGIC_RAM;
        s->min_el_deg = 5;
        s->deadband_10hz = 30;
    }
    return s;
}

/* --- Small string & formatting helpers (zero libc) --- */
static char *put_str(char *p, const char *s)
{
    while (*s)
        *p++ = *s++;
    *p = 0;
    return p;
}

static char *put_u32(char *p, uint32_t v, int pad)
{
    char t[12];
    int n = 0;
    do {
        t[n++] = (char)('0' + (v % 10u));
        v /= 10u;
    } while (v);
    while (n < pad)
        t[n++] = '0';
    while (n--)
        *p++ = t[n];
    *p = 0;
    return p;
}

static char *put_i32(char *p, int32_t v, int show_plus)
{
    if (v < 0) {
        *p++ = '-';
        v = -v;
    } else if (show_plus) {
        *p++ = '+';
    }
    return put_u32(p, (uint32_t)v, 1);
}

static char *put_freq(char *p, uint32_t f10)
{
    /* 10 Hz units -> "145.8035" (MHz with 4 decimal places = 100 Hz resolution) */
    uint32_t mhz = f10 / 100000u;
    uint32_t frac = (f10 % 100000u + 5u) / 10u;
    if (frac >= 10000u) {
        mhz++;
        frac -= 10000u;
    }
    p = put_u32(p, mhz, 3);
    *p++ = '.';
    return put_u32(p, frac, 4);
}

static char *put_mmss(char *p, uint32_t sec)
{
    if (sec >= 3600u) {
        uint32_t h = sec / 3600u;
        uint32_t m = (sec % 3600u) / 60u;
        p = put_u32(p, h > 99u ? 99u : h, 2);
        *p++ = 'h';
        return put_u32(p, m, 2);
    }
    p = put_u32(p, sec / 60u, 2);
    *p++ = ':';
    return put_u32(p, sec % 60u, 2);
}

/* --- IEEE CRC32 (matches Python zlib.crc32, zero lookup table) --- */
static uint32_t crc32_upd(uint32_t crc, const uint8_t *buf, uint32_t len)
{
    crc = ~crc;
    for (uint32_t i = 0; i < len; i++) {
        crc ^= buf[i];
        for (int b = 0; b < 8; b++)
            crc = (crc & 1u) ? ((crc >> 1) ^ 0xEDB88320u) : (crc >> 1);
    }
    return ~crc;
}

/* --- Parse own live GPS coordinate string ("40.12345N" / "105.23456W") --- */
static int parse_gps_deg(const volatile uint8_t *str, double *out)
{
    uint32_t ip = 0, fp = 0, fdiv = 1;
    int dot = 0, digits = 0;
    char hemi = 0;
    for (int i = 0; i < 15; i++) {
        uint8_t c = str[i];
        if (!c)
            break;
        if (c == '.') {
            dot = 1;
        } else if (c >= '0' && c <= '9') {
            digits++;
            if (!dot) {
                ip = ip * 10u + (uint32_t)(c - '0');
            } else if (fdiv < 1000000u) {
                fp = fp * 10u + (uint32_t)(c - '0');
                fdiv *= 10u;
            }
        } else if (c == 'N' || c == 'S' || c == 'E' || c == 'W') {
            hemi = (char)c;
            break;
        }
    }
    if (!digits || !hemi)
        return 0;
    double v = (double)ip + (double)fp / (double)fdiv;
    if (hemi == 'S' || hemi == 'W')
        v = -v;
    *out = v;
    return 1;
}

static void refresh_observer(struct sat_state *s, const struct sat_nand_hdr *hdr)
{
    double lat = 0.0, lon = 0.0;
    if (gps_fix_valid && parse_gps_deg(gps_lat_str, &lat) && parse_gps_deg(gps_lon_str, &lon)) {
        s->obs_lat = lat;
        s->obs_lon = lon;
        s->obs_alt = hdr ? (double)hdr->home_alt_m : 0.0;
        s->obs_gps = 1;
    } else if (hdr) {
        s->obs_lat = (double)hdr->home_lat_1e6 * 1.0e-6;
        s->obs_lon = (double)hdr->home_lon_1e6 * 1.0e-6;
        s->obs_alt = (double)hdr->home_alt_m;
        s->obs_gps = 0;
    }
}

/* --- SPI NAND SAT2 database reader --- */
static int load_nand_hdr(struct sat_state *s, struct sat_nand_hdr *hdr)
{
    uint32_t blk = nand_blk_is_active(SAT_NAND_A) ? SAT_NAND_A
                 : nand_blk_is_active(SAT_NAND_B) ? SAT_NAND_B : 0u;
    s->nand_blk = blk;
    s->has_db = 0;
    s->sat_count = 0;
    if (!blk)
        return 0;
    spiflash_read_span(blk, (uint8_t *)hdr, sizeof(*hdr));
    if (hdr->magic != SAT_MAGIC || hdr->version != SAT_HDR_VERSION ||
        hdr->count == 0 || hdr->count > SAT_MAX_SATS)
        return 0;
    /* Verify CRC32 streaming one 128-byte record at a time (no big stack/RAM buffer) */
    uint32_t crc = crc32_upd(0u, (const uint8_t *)hdr, 28u);
    struct sat_rec tmp;
    for (uint32_t i = 0; i < hdr->count; i++) {
        spiflash_read_span(blk + sizeof(*hdr) + i * sizeof(tmp), (uint8_t *)&tmp, sizeof(tmp));
        crc = crc32_upd(crc, (const uint8_t *)&tmp, sizeof(tmp));
    }
    if (crc != hdr->crc32)
        return 0;
    s->has_db = 1;
    s->sat_count = (uint8_t)hdr->count;
    s->min_el_deg = hdr->min_el_deg ? hdr->min_el_deg : 5u;
    s->deadband_10hz = hdr->rx_deadband_10hz ? hdr->rx_deadband_10hz : 30u;
    refresh_observer(s, hdr);
    return 1;
}

static void read_sat_rec(const struct sat_state *s, uint32_t idx, struct sat_rec *dst)
{
    spiflash_read_span(s->nand_blk + sizeof(struct sat_nand_hdr) + idx * sizeof(*dst),
                       (uint8_t *)dst, sizeof(*dst));
}

/* Incremental pass scan: 1 satellite per p14 tick so keypad_scan / power_switch_poll never stall. */
static void scan_start(struct sat_state *s)
{
    struct sat_nand_hdr hdr;
    s->list_len = 0;
    s->cursor = 0;
    s->top = 0;
    s->scan_idx = 0;
    if (!load_nand_hdr(s, &hdr)) {
        s->need_scan = 0;
        s->dirty = D_FULL | D_DATA;
        app_event_post(1u);
        return;
    }
    s->last_s = RTC_GetCounter();
    if (s->last_s < 1577836800u && hdr.updated_unix >= 1577836800u)
        s->last_s = hdr.updated_unix;      /* fallback if radio RTC wasn't set */
    s->need_scan = 2;                      /* scanning in progress (scan_idx .. sat_count-1) */
    s->dirty |= D_DATA;
    app_event_post(POST_BIT);
}

static void scan_step(struct sat_state *s)
{
    if (s->scan_idx >= s->sat_count) {
        s->need_scan = 0;
        s->dirty = D_FULL | D_DATA;
        app_event_post(1u);
        return;
    }
    uint32_t i = s->scan_idx++;
    struct sat_rec rec;
    struct sgp4_ctx ctx;
    struct sat_pass pass;
    read_sat_rec(s, i, &rec);
    sgp4_init(&ctx, &rec);
    if (ctx.ok) {
        int ok = sat_find_pass(&ctx, s->last_s, 86400u, (int)s->min_el_deg,
                               s->obs_lat, s->obs_lon, s->obs_alt, &pass);
        if (!ok) {
            pass.aos_unix = 0xFFFFFFFFu;
            pass.los_unix = 0u;
            pass.max_el_deg = -1;
            pass.live = 0;
        }
        uint32_t key_live = pass.live;
        uint32_t key_aos  = pass.aos_unix;
        uint32_t pos = s->list_len;
        while (pos > 0) {
            struct sat_list_item *prev = &s->list[pos - 1];
            int better = (key_live > prev->live) ||
                         (key_live == prev->live && key_aos < prev->aos);
            if (!better)
                break;
            if (pos < SAT_LIST_MAX)
                s->list[pos] = *prev;
            pos--;
        }
        if (pos < SAT_LIST_MAX) {
            struct sat_list_item *it = &s->list[pos];
            it->idx = (uint8_t)i;
            it->live = pass.live;
            it->max_el = pass.max_el_deg;
            it->aos = pass.aos_unix;
            it->los = pass.los_unix;
            for (int k = 0; k < 7; k++)
                it->name[k] = rec.name[k];
            it->name[7] = 0;
            if (s->list_len < SAT_LIST_MAX)
                s->list_len++;
        }
    }
    if (s->scan_idx >= s->sat_count) {
        s->need_scan = 0;
        s->dirty = D_FULL | D_DATA;
    } else {
        s->dirty |= D_DATA;                /* live progress update on LCD */
    }
    app_event_post(POST_BIT);
}

/* --- RF tuning & clean restore (RAM-only cur_chan_rec, zero NAND wear) --- */
static uint8_t ctcss_to_idx(uint16_t tone_10hz)
{
    if (!tone_10hz)
        return 0;
    for (uint32_t i = 0; i < 50u; i++) {
        int diff = (int)CTCSS_TAB[i] - (int)tone_10hz;
        if (diff >= -2 && diff <= 2)
            return (uint8_t)(i + 1u);      /* 1-based AnyTone CTCSS index */
    }
    return 0;
}

static void sat_rf_save(struct sat_state *s)
{
    if (s->rf_saved || !cur_chan_rec)
        return;
    for (uint32_t i = 0; i < 16u; i++)
        s->saved_rec[i] = cur_chan_rec[i];
    s->prev_dw = radio_settings[0x2Du];
    s->prev_ps = radio_settings[0x0Bu];
    radio_settings[0x2Du] = 0;             /* pause dual watch while tracking */
    radio_settings[0x0Bu] = 0;             /* pause power save */
    s->rf_saved = 1;
}

static void sat_rf_restore(struct sat_state *s)
{
    if (!s->rf_saved)
        return;
    if (cur_chan_rec) {
        for (uint32_t i = 0; i < 16u; i++)
            cur_chan_rec[i] = s->saved_rec[i];
    }
    radio_settings[0x2Du] = s->prev_dw;
    radio_settings[0x0Bu] = s->prev_ps;
    s->rf_saved = 0;
    s->tuned_rx = 0;
    s->tuned_tx = 0;
    sides_reload_freqs();
    chan_apply();
    rf_cmd_post(1);
}

static void sat_apply_rf(struct sat_state *s, uint32_t rx_f, uint32_t tx_f, int force_rx)
{
    if (!cur_chan_rec || !s->rf_saved)
        return;
    uint8_t *r = cur_chan_rec;
    /* Analog mode (bits 1:0 = 0), power (bits 3:2), bandwidth (bits 5:4: 0=12.5k, 1=25k) */
    r[8] = (uint8_t)((r[8] & ~0x3Fu) | ((s->pwr & 3u) << 2) |
                     ((s->cur_rec.flags & SAT_FLAG_WIDE25K) ? 0x10u : 0x00u));
    /* RX/TX CTCSS (docs/ui.md: rec[9] bits 1:0 = RX CDT type, bits 3:2 = TX CDT type; 1=CTC) */
    uint8_t rx_idx = ctcss_to_idx(s->cur_rec.rx_ctcss_10hz);
    uint16_t tx_tone = (s->arm_on && s->cur_rec.arm_ctcss_10hz)
                       ? s->cur_rec.arm_ctcss_10hz : s->cur_rec.tx_ctcss_10hz;
    uint8_t tx_idx = ctcss_to_idx(tx_tone);
    r[9] = (uint8_t)((r[9] & ~0x0Fu) | (rx_idx ? 0x01u : 0x00u) | (tx_idx ? 0x04u : 0x00u));
    r[0x0Au] = rx_idx;
    r[0x0Bu] = tx_idx;

    int rx_chg = force_rx;
    if (rx_f) {
        int32_t d = (int32_t)rx_f - (int32_t)s->tuned_rx;
        if (d < 0) d = -d;
        if (!s->tuned_rx || (uint32_t)d >= s->deadband_10hz)
            rx_chg = 1;
    }
    if (rx_chg && rx_f) {
        freq_10hz_to_bcd(rx_f, r);
        s->tuned_rx = rx_f;
    }
    if (tx_f) {
        freq_10hz_to_bcd(tx_f, r + 4);
        s->tuned_tx = tx_f;
    } else if (rx_f) {
        freq_10hz_to_bcd(rx_f, r + 4);
        s->tuned_tx = 0;
    }
    if (rx_chg && !rf_tx_active) {
        sides_reload_freqs();
        chan_apply();
        rf_cmd_post(1);
    }
}

static void sat_update_track(struct sat_state *s, int force_rf)
{
    uint32_t now = RTC_GetCounter();
    s->last_s = now;
    if (!sat_look_at(&s->cur_ctx, now, s->obs_lat, s->obs_lon, s->obs_alt, &s->cur_look))
        return;
    /* Refresh pass window if current pass ended */
    if (s->cur_pass.los_unix && now > s->cur_pass.los_unix + 5u) {
        sat_find_pass(&s->cur_ctx, now, 86400u, (int)s->min_el_deg,
                      s->obs_lat, s->obs_lon, s->obs_alt, &s->cur_pass);
    }
    int inv = (s->cur_rec.flags & SAT_FLAG_INVERT) != 0;
    uint32_t rx_f = sat_doppler_10hz(s->cur_rec.rx_freq_10hz, s->cur_look.range_rate_kms, 0, inv);
    uint32_t tx_f = sat_doppler_10hz(s->cur_rec.tx_freq_10hz, s->cur_look.range_rate_kms, 1, inv);
    if (rx_f && (int32_t)rx_f + s->fine_10hz > 0)
        rx_f = (uint32_t)((int32_t)rx_f + s->fine_10hz);
    if (tx_f && (int32_t)tx_f + (inv ? -s->fine_10hz : s->fine_10hz) > 0)
        tx_f = (uint32_t)((int32_t)tx_f + (inv ? -s->fine_10hz : s->fine_10hz));
    sat_apply_rf(s, rx_f, tx_f, force_rf);
    s->dirty |= D_DATA;
    app_event_post(1u);
}

static void sat_start_track(struct sat_state *s, uint32_t list_pos)
{
    if (list_pos >= s->list_len)
        return;
    struct sat_rec full;
    read_sat_rec(s, s->list[list_pos].idx, &full);
    sgp4_init(&s->cur_ctx, &full);
    if (!s->cur_ctx.ok)
        return;
    for (int k = 0; k < 12; k++)
        s->cur_rec.name[k] = full.name[k];
    s->cur_rec.rx_freq_10hz   = full.rx_freq_10hz;
    s->cur_rec.tx_freq_10hz   = full.tx_freq_10hz;
    s->cur_rec.aprs_freq_10hz = full.aprs_freq_10hz;
    s->cur_rec.rx_ctcss_10hz  = full.rx_ctcss_10hz;
    s->cur_rec.tx_ctcss_10hz  = full.tx_ctcss_10hz;
    s->cur_rec.arm_ctcss_10hz = full.arm_ctcss_10hz;
    s->cur_rec.flags          = full.flags;
    s->cur_rec.default_pwr    = full.default_pwr;
    uint32_t now = RTC_GetCounter();
    sat_find_pass(&s->cur_ctx, now, 86400u, (int)s->min_el_deg,
                  s->obs_lat, s->obs_lon, s->obs_alt, &s->cur_pass);
    s->pwr = s->cur_rec.default_pwr & 3u;
    s->arm_on = 0;
    s->fine_10hz = 0;
    s->tuned_rx = 0;
    s->tuned_tx = 0;
    sat_rf_save(s);
    s->active = ACT_TRACK;
    s->dirty = D_FULL | D_DATA;
    sat_update_track(s, 1);
}

static void sat_exit_all(struct sat_state *s)
{
    sat_rf_restore(s);
    s->active = ACT_OFF;
    s->need_scan = 0;
    if (screen_id == SAT_SCREEN)
        screen_id = 0;
    app_event_post(0xFFFFFFFFu);
}

/* --- LCD low-level drawing helpers (called only in sat_render under lcd_bus_sem) --- */
static void lcd_byte(uint32_t b)
{
    lcd_bus_put_byte(b);
    GPIO_ResetBits(GPIOB, 0x2000u);
    GPIO_SetBits(GPIOB, 0x2000u);
}

static void lcd_px(int x, int y, uint16_t color)
{
    if (x < 0 || x >= 160 || y < 0 || y >= 128)
        return;
    lcd_set_window((uint32_t)x, (uint32_t)y, (uint32_t)x, (uint32_t)y);
    lcd_write_cmd(0x2Cu);
    GPIO_ResetBits(GPIOB, 0x1000u);
    GPIO_SetBits(GPIOB, 0x400u);
    lcd_byte(color >> 8);
    lcd_byte(color & 0xFFu);
    GPIO_SetBits(GPIOB, 0x1000u);
}

static void lcd_box(int x, int y, int sz, uint16_t color)
{
    int x0 = x - sz / 2, y0 = y - sz / 2;
    int x1 = x0 + sz - 1, y1 = y0 + sz - 1;
    if (x0 < 0) x0 = 0;
    if (y0 < 0) y0 = 0;
    if (x1 > 159) x1 = 159;
    if (y1 > 127) y1 = 127;
    if (x0 <= x1 && y0 <= y1)
        lcd_fill_rect_rounded((uint32_t)x0, (uint32_t)y0, (uint32_t)x1, (uint32_t)y1, color);
}

/* Midpoint circle outline for the polar sky radar */
static void lcd_circle(int cx, int cy, int r, uint16_t color)
{
    int x = r, y = 0, err = 1 - r;
    while (x >= y) {
        lcd_px(cx + x, cy + y, color); lcd_px(cx + y, cy + x, color);
        lcd_px(cx - y, cy + x, color); lcd_px(cx - x, cy + y, color);
        lcd_px(cx - x, cy - y, color); lcd_px(cx - y, cy - x, color);
        lcd_px(cx + y, cy - x, color); lcd_px(cx + x, cy - y, color);
        y++;
        if (err < 0) {
            err += 2 * y + 1;
        } else {
            x--;
            err += 2 * (y - x) + 1;
        }
    }
}

static void draw_txt(uint32_t x, uint32_t y, int w, int h, int font, const char *s, uint16_t fg, uint16_t bg)
{
    uint16_t ofg = ui_fg_color, obg = ui_bg_color;
    ui_fg_color = fg;
    ui_bg_color = bg;
    lcd_draw_text(x, y, w, h, font, s, 0, 0xFF);
    ui_fg_color = ofg;
    ui_bg_color = obg;
}

static void draw_header(struct sat_state *s, const char *title)
{
    lcd_fill_rect_rounded(0, 0, 159, 14, C_BLUE);
    draw_txt(3, 2, 92, 10, 10, title, C_WHITE, C_BLUE);
    draw_txt(96, 2, 28, 10, 8, s->obs_gps ? "GPS" : "HOM", s->obs_gps ? C_GREEN : C_YELLOW, C_BLUE);
    uint32_t now = RTC_GetCounter();
    uint32_t hh = (now / 3600u) % 24u;
    uint32_t mm = (now / 60u) % 60u;
    char tb[8];
    char *p = put_u32(tb, hh, 2);
    *p++ = ':';
    put_u32(p, mm, 2);
    draw_txt(126, 2, 32, 10, 8, tb, C_WHITE, C_BLUE);
}

static void paint_list(struct sat_state *s)
{
    if (s->dirty & D_FULL)
        lcd_fill_rect_rounded(0, 0, 159, 127, C_BLACK);
    draw_header(s, "SATELLITE");
    if (s->need_scan) {
        char pbuf[20];
        char *pp = put_str(pbuf, "Predicting ");
        if (s->sat_count) {
            pp = put_u32(pp, s->scan_idx, 1);
            *pp++ = '/';
            pp = put_u32(pp, s->sat_count, 1);
            put_str(pp, "  ");
        } else {
            put_str(pp, "...");
        }
        draw_txt(14, 56, 134, 12, 10, pbuf, C_CYAN, C_BLACK);
        return;
    }
    if (!s->has_db || s->list_len == 0) {
        draw_txt(14, 46, 136, 12, 10, "No SAT2 Data", C_YELLOW, C_BLACK);
        draw_txt(10, 66, 144, 12, 8, "Run tools/sat_update.py", C_GRAY, C_BLACK);
        return;
    }
    uint32_t now = RTC_GetCounter();
    for (uint32_t row = 0; row < VISIBLE_ROWS; row++) {
        uint32_t idx = s->top + row;
        uint32_t y = 17u + row * 18u;
        uint16_t bg = (idx == s->cursor && idx < s->list_len) ? C_BLUE : C_BLACK;
        lcd_fill_rect_rounded(0, y, 159, y + 16u, bg);
        if (idx >= s->list_len)
            continue;
        struct sat_list_item *it = &s->list[idx];
        uint16_t fg = it->live ? C_GREEN : C_WHITE;
        draw_txt(3, y + 3u, 60, 10, 10, it->name, fg, bg);
        char buf[16];
        if (it->live) {
            put_str(buf, "LIVE");
        } else if (it->aos == 0xFFFFFFFFu) {
            put_str(buf, "--:--");
        } else {
            uint32_t dt = it->aos > now ? it->aos - now : 0u;
            put_mmss(buf, dt);
        }
        draw_txt(66, y + 3u, 48, 10, 10, buf, it->live ? C_GREEN : C_CYAN, bg);
        char elb[8];
        if (it->max_el >= 0) {
            char *p = put_u32(elb, (uint32_t)it->max_el, 2);
            *p++ = 'd'; *p = 0;
        } else {
            put_str(elb, "--");
        }
        draw_txt(122, y + 3u, 34, 10, 10, elb, C_YELLOW, bg);
    }
}

static void radar_xy(int cx, int cy, int R, double az_deg, double el_deg, int *x, int *y)
{
    if (el_deg < 0.0) el_deg = 0.0;
    if (el_deg > 90.0) el_deg = 90.0;
    double r = (double)R * (90.0 - el_deg) * (1.0 / 90.0);
    double ar = az_deg * SAT_DEG2RAD;
    *x = cx + (int)(r * sin(ar) + (sin(ar) >= 0.0 ? 0.5 : -0.5));
    *y = cy - (int)(r * cos(ar) + (cos(ar) >= 0.0 ? 0.5 : -0.5));
}

static void paint_track(struct sat_state *s)
{
    static const char *const PWR_STR[4] = { "LO", "MI", "HI", "TB" };
    const int CX = 40, CY = 54, R = 33;

    if (s->dirty & D_FULL)
        lcd_fill_rect_rounded(0, 0, 159, 127, C_BLACK);
    draw_header(s, s->cur_rec.name);

    /* Polar radar panel (left) */
    lcd_fill_rect_rounded(2, 17, 78, 91, C_BLACK);
    lcd_circle(CX, CY, R, C_GRAY);
    lcd_circle(CX, CY, (R * 2) / 3, C_DGRAY);
    lcd_circle(CX, CY, R / 3, C_DGRAY);
    for (int d = -R; d <= R; d += 2) {
        lcd_px(CX + d, CY, C_DGRAY);
        lcd_px(CX, CY + d, C_DGRAY);
    }
    draw_txt((uint32_t)(CX - 2), 16, 8, 8, 8, "N", C_CYAN, C_BLACK);

    /* Predicted pass trajectory arc (9 points AOS -> LOS) */
    if (s->cur_pass.los_unix > s->cur_pass.aos_unix) {
        uint32_t span = s->cur_pass.los_unix - s->cur_pass.aos_unix;
        struct sat_look lk;
        for (uint32_t k = 0; k <= 8u; k++) {
            uint32_t tt = s->cur_pass.aos_unix + (span * k) / 8u;
            if (sat_look_at(&s->cur_ctx, tt, s->obs_lat, s->obs_lon, s->obs_alt, &lk) && lk.el_deg >= 0.0) {
                int px, py;
                radar_xy(CX, CY, R, lk.az_deg, lk.el_deg, &px, &py);
                lcd_box(px, py, 2, C_DCYAN);
            }
        }
    }
    /* Current satellite dot */
    {
        int sx, sy;
        radar_xy(CX, CY, R, s->cur_look.az_deg, s->cur_look.el_deg, &sx, &sy);
        lcd_box(sx, sy, 5, s->cur_look.el_deg >= 0.0 ? C_GREEN : C_RED);
    }

    /* Right telemetry column */
    char b[20];
    int32_t az_i = (int32_t)(s->cur_look.az_deg + 0.5);
    int32_t el_i = (int32_t)(s->cur_look.el_deg >= 0.0 ? s->cur_look.el_deg + 0.5 : s->cur_look.el_deg - 0.5);
    char *p = put_str(b, "AZ ");
    p = put_u32(p, az_i >= 360 ? 0u : (uint32_t)az_i, 3);
    draw_txt(82, 18, 76, 12, 10, b, C_WHITE, C_BLACK);

    p = put_str(b, "EL ");
    put_i32(p, el_i, 1);
    draw_txt(82, 32, 76, 12, 10, b, el_i >= 0 ? C_GREEN : C_GRAY, C_BLACK);

    uint32_t now = RTC_GetCounter();
    if (el_i >= 0 && s->cur_pass.los_unix > now) {
        p = put_str(b, "LOS ");
        put_mmss(p, s->cur_pass.los_unix - now);
        draw_txt(82, 46, 76, 12, 10, b, C_GREEN, C_BLACK);
    } else if (s->cur_pass.aos_unix > now && s->cur_pass.aos_unix != 0xFFFFFFFFu) {
        p = put_str(b, "AOS ");
        put_mmss(p, s->cur_pass.aos_unix - now);
        draw_txt(82, 46, 76, 12, 10, b, C_CYAN, C_BLACK);
    } else {
        draw_txt(82, 46, 76, 12, 10, "NO PASS ", C_GRAY, C_BLACK);
    }

    p = put_str(b, "R ");
    p = put_u32(p, (uint32_t)(s->cur_look.range_km + 0.5), 1);
    put_str(p, "km ");
    draw_txt(82, 60, 76, 12, 8, b, C_GRAY, C_BLACK);

    p = put_str(b, "P:");
    p = put_str(p, PWR_STR[s->pwr & 3u]);
    if (s->arm_on && s->cur_rec.arm_ctcss_10hz)
        put_str(p, " ARM");
    else if (s->cur_rec.flags & SAT_FLAG_APRS)
        put_str(p, " APR");
    else
        put_str(p, "    ");
    draw_txt(82, 74, 76, 12, 8, b, s->arm_on ? C_YELLOW : C_ORANGE, C_BLACK);

    /* Bottom RX / TX Doppler bar */
    lcd_fill_rect_rounded(0, 94, 159, 127, C_DGRAY);
    p = put_str(b, "RX ");
    p = s->tuned_rx ? put_freq(p, s->tuned_rx) : put_str(p, "---.----");
    if (s->fine_10hz != 0) {
        *p++ = ' ';
        put_i32(p, s->fine_10hz / 100, 1); /* kHz*10 / 100 = 1 kHz; or show 100 Hz */
    }
    draw_txt(4, 97, 152, 12, 10, b, C_CYAN, C_DGRAY);

    p = put_str(b, "TX ");
    p = s->tuned_tx ? put_freq(p, s->tuned_tx) : put_str(p, "RX ONLY ");
    draw_txt(4, 112, 152, 12, 10, b, C_YELLOW, C_DGRAY);
}

/* --- Main Menu hooks (chained cleanly with tnc) --- */
static int is_our_menu(struct sat_state *s)
{
    uint32_t id = s->my_id;
    return id >= 12u && id < NROWS && (uintptr_t)list_items >= 0x20000000u &&
           list_items[id] == LBL_SAT;
}

uint32_t sat_menu_count(uint32_t n)
{
    uint32_t c = sat_next_menu_count(n);
    struct sat_state *s = ST();
    uint32_t id = menu_top_vis_to_id(c);
    if (n > 12u || id < n || id >= NROWS)
        return c;
    for (uint32_t i = 0; i < id; i++)
        s->items[i] = list_items[i];
    s->my_vis = (uint8_t)c;
    s->my_id = (uint8_t)id;
    s->items[id] = LBL_SAT;
    list_items = s->items;
    return c + 1u;
}

void sat_menu_enter(uint32_t node, uint32_t redraw)
{
    struct sat_state *s = ST();
    if (!is_our_menu(s) || list_cursor != s->my_vis) {
        sat_next_menu_enter(node, redraw);
        return;
    }
    /* Enter Satellite mode (screen 0x22); defer pass scan to p14 so p10 never stalls */
    s->active = ACT_LIST;
    s->need_scan = 1;
    s->dirty = D_FULL | D_DATA;
    screen_id = SAT_SCREEN;
    app_event_post(0x80000000u | POST_BIT);
}

/* 16x16 RGB565 satellite dish icon */
static const char SAT_ICON[16][17] = {
    "................", ".........cc.....", "........c..c....", ".......c.cc.....",
    "..cc....c...c...", ".cWWc......c....", ".cWWWc....c.....", "..cWWWc.........",
    "...cWWWc........", "....cWWWc.......", ".....cWWc.......", "......cc.L......",
    "........LL......", ".......LLLL.....", "......LLLLLL....", "................",
};

static uint16_t sat_icon_px(char ch, uint16_t bg)
{
    switch (ch) {
    case 'c': return C_CYAN;
    case 'W': return C_WHITE;
    case 'L': return C_GRAY;
    default:  return bg;
    }
}

uint32_t sat_icon(int x0, int y, int w, int h, int ix, int iy, uint32_t addr)
{
    uint32_t r = sat_next_icon(x0, y, w, h, ix, iy, addr);
    struct sat_state *s = ST();
    uint32_t off = addr - 0x1A0000u;
    uint32_t want_slot = (uint32_t)(s->my_id - 1u) + (menu_icon_shift ? 1u : 0u);
    if (!is_our_menu(s) || off >= 0x4000u || ((off & 0x1FFFu) >> 9) != want_slot)
        return r;
    uint16_t bg = (off & 0x2000u) ? C_BLUE : C_BLACK;
    lcd_set_window((uint32_t)ix, (uint32_t)iy, (uint32_t)ix + 15u, (uint32_t)iy + 15u);
    lcd_write_cmd(0x2Cu);
    for (uint32_t x = 0; x < 16u; x++) {
        GPIO_ResetBits(GPIOB, 0x1000u);
        GPIO_SetBits(GPIOB, 0x400u);
        for (uint32_t yy = 0; yy < 16u; yy++) {
            uint16_t c = sat_icon_px(SAT_ICON[yy][x], bg);
            lcd_byte(c >> 8);
            lcd_byte(c & 0xFFu);
        }
        GPIO_SetBits(GPIOB, 0x1000u);
    }
    return r;
}

/* --- p10 key & PTT hooks (chained with scope and snake) --- */
void sat_key(void)
{
    struct sat_state *s = ST();
    if (!s->active || screen_id != SAT_SCREEN) {
        if (s->active && screen_id != SAT_SCREEN)
            sat_exit_all(s);               /* another screen took over: restore RF cleanly */
        sat_next_key();
        return;
    }
    ui_activity_wake();
    uint8_t k = key_code;
    if (s->active == ACT_LIST) {
        if (k == K_EXIT) {
            sat_exit_all(s);
            return;
        }
        if (k == K_DOWN || k == K_CW) {
            if (s->list_len && s->cursor + 1u < s->list_len) {
                s->cursor++;
                if (s->cursor >= s->top + VISIBLE_ROWS)
                    s->top = (uint8_t)(s->cursor - VISIBLE_ROWS + 1u);
                s->dirty |= D_DATA;
                app_event_post(1u);
            }
            return;
        }
        if (k == K_UP || k == K_CCW) {
            if (s->cursor > 0) {
                s->cursor--;
                if (s->cursor < s->top)
                    s->top = s->cursor;
                s->dirty |= D_DATA;
                app_event_post(1u);
            }
            return;
        }
        if (k == K_MENU && s->list_len && !s->need_scan) {
            sat_start_track(s, s->cursor);
            return;
        }
        if (k == K_P1) {
            s->need_scan = 1;
            s->dirty |= D_DATA;
            app_event_post(1u);
            return;
        }
        return;
    }

    /* ACT_TRACK */
    if (k == K_EXIT) {
        sat_rf_restore(s);
        s->active = ACT_LIST;
        s->dirty = D_FULL | D_DATA;
        app_event_post(1u);
        return;
    }
    if (k == K_CW || k == K_UP) {
        if (s->fine_10hz < 5000)           /* +/-50 kHz max fine-tune */
            s->fine_10hz = (int16_t)(s->fine_10hz + 50);
        sat_update_track(s, 1);
        return;
    }
    if (k == K_CCW || k == K_DOWN) {
        if (s->fine_10hz > -5000)
            s->fine_10hz = (int16_t)(s->fine_10hz - 50);
        sat_update_track(s, 1);
        return;
    }
    if (k == K_STAR) {
        s->pwr = (uint8_t)((s->pwr + 1u) & 3u);
        sat_update_track(s, 1);
        return;
    }
    if (k == K_P1 && s->cur_rec.arm_ctcss_10hz) {
        s->arm_on = (uint8_t)!s->arm_on;
        sat_update_track(s, 1);
        return;
    }
    if (k == K_P2 && s->cur_rec.aprs_freq_10hz) {
        int inv = (s->cur_rec.flags & SAT_FLAG_INVERT) != 0;
        aprs_tx_freq_10hz = sat_doppler_10hz(s->cur_rec.aprs_freq_10hz, s->cur_look.range_rate_kms, 1, inv);
        aprs_tx_restore_after = 1;
        rf_cmd_post(0x16);
        return;
    }
}

void sat_ptt(void)
{
    struct sat_state *s = ST();
    if (s->active == ACT_TRACK && screen_id == SAT_SCREEN) {
        if (!s->cur_rec.tx_freq_10hz)
            return;                        /* RX-only bird (e.g. NOAA/METEOR): block TX */
        /* Refresh exact live Doppler TX freq & CTCSS/Arm tone right before keying */
        sat_update_track(s, 1);
        sat_next_ptt();
        return;
    }
    if (s->active == ACT_LIST && screen_id == SAT_SCREEN)
        sat_exit_all(s);                   /* PTT from pass list: exit cleanly and transmit on normal ch */
    sat_next_ptt();
}

/* --- p12 display render hook (chained with scope and snake) --- */
void sat_render(void)
{
    struct sat_state *s = ST();
    if (!s->active || screen_id != SAT_SCREEN) {
        sat_next_render();
        return;
    }
    if (!s->dirty)
        return;
    uint8_t err;
    OSSemPend(lcd_bus_sem, 0, &err);
    if (s->active == ACT_LIST)
        paint_list(s);
    else if (s->active == ACT_TRACK)
        paint_track(s);
    s->dirty = 0;
    disp_dirty_bits = 0;
    OSSemPost(lcd_bus_sem);
}

/* --- p14 housekeeping hook (10 ms; chained on aprs_rx_frame_process) --- */
void sat_p14(void)
{
    struct sat_state *s = ST();
    if (s->active) {
        if (screen_id != SAT_SCREEN) {
            sat_exit_all(s);
        } else if (s->need_scan == 1) {
            scan_start(s);
        } else if (s->need_scan == 2) {
            scan_step(s);
        } else {
            uint32_t now = RTC_GetCounter();
            if (now != s->last_s) {
                if (s->active == ACT_TRACK) {
                    sat_update_track(s, 0);
                } else {
                    s->last_s = now;
                    s->dirty |= D_DATA;
                    app_event_post(1u);
                }
            }
        }
    }
    sat_next_p14();
}
