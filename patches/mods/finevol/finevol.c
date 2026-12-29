/* finevol: the volume knob moves the speaker gain in 1 dB steps.
 *
 * Stock (battery_monitor_step, p14) turns the knob into 16 levels, and vol_gain_idx picks a codec gain for
 * each: 1 dB apart near the top, up to 9 dB apart near the bottom. Here the knob's travel is divided evenly
 * over every gain from -6 dB to the maximum the Max Vol setting allows (vol_gain_idx's last column), so the
 * bottom of the range and the maximum are stock's.
 *
 * vol_level_cur holds the fine level (what battery_monitor_step compares with). vol_level keeps a 0-15
 * level, because its other readers need that range: amp mute, beeps, FM chip (4-bit field), Bluetooth.
 * In the test modes everything is passed through to stock. */
#include "fw.h"

struct state { uint8_t fine; };             /* 0 = mute, 1..gains() */
#define S ((volatile struct state *)MOD_RAM)

#define KNOB_LO    0x78                     /* stock's end stops (vol_knob_level) */
#define KNOB_SPAN  (0xF60 - KNOB_LO)
#define BAR_X0     0x21
#define BAR_W      90

static int stock_only(void)
{
    return factory_test_mode || bt_factory_test || vol_pc_override;
}

/* number of 1 dB gains the current Max Vol / Ear Max Vol setting allows (21-36) */
static uint32_t gains(void)
{
    uint32_t m = radio_settings[earphone_plugged ? 0x52 : 0x3B];
    if (m > 8)
        m = 8;
    return vol_gain_idx[m * 15 + 14] + 1;
}

/* stock level and the knob value vol_knob_level leaves (offset removed between the end stops) -> fine */
static uint32_t fine_level(uint32_t level, uint32_t knob)
{
    if (level == 0)
        return 0;
    return level >= 15 ? gains() : 1 + knob * gains() / KNOB_SPAN;
}

static uint32_t fine_now(void)
{
    uint32_t f = S->fine, n = gains();      /* the maximum may have changed since */
    return f > n ? n : f;
}

/* main, before the OS and sct_key_init: start on the fine level so that the first poll changes nothing */
void finevol_init(void)
{
    battery_volume_init();
    uint32_t knob = vol_knob_last, level = vol_level_cur;
    if (level != 0 && level < 15)
        vol_knob_last = knob -= KNOB_LO;    /* as vol_level_set would leave it: hysteresis from the start */
    S->fine = fine_level(level, knob);
    if (!stock_only())
        vol_level_cur = S->fine;
}

/* battery_monitor_step: vol_knob_level() */
uint32_t finevol_level(void)
{
    uint32_t level = vol_knob_level();
    return stock_only() ? level : fine_level(level, vol_knob_avg);
}

/* battery_monitor_step: vol_level_set(level) */
void finevol_set(uint32_t f)
{
    if (stock_only()) {
        vol_level_set(f);
        return;
    }
    uint32_t level = f ? 1 + (f - 1) * 14 / (gains() - 1) : 0;
    if (level > 15)
        level = 15;
    S->fine = f;
    vol_level_set(level);                   /* popup, FM, BT, and the gain through finevol_gain */
    if (vol_level_cur == level)             /* not if another task has just asked for a refresh (0xFF) */
        vol_level_cur = f;
}

/* vol_codec_gain_send: sct_op_dispatch(2, 0xD, 0, &code, 1) */
int finevol_gain(int op, uint32_t id, uint32_t arg, uint32_t *code, uint32_t len)
{
    uint32_t f = fine_now();
    if (!stock_only() && vol_level && f)
        *code = vol_gain_code[f - 1];
    return sct_op_dispatch(op, id, arg, code, len);
}

/* popup_paint, volume bar: the filled part, then the rest (stock skips that at level 15 = full) */
static uint32_t bar_end(uint32_t stock_x)
{
    return stock_only() ? stock_x : BAR_X0 + BAR_W * fine_now() / gains();
}

void finevol_bar(uint32_t x0, uint32_t y0, uint32_t x1, uint32_t y1, uint32_t color)
{
    lcd_fill_rect_rounded(x0, y0, bar_end(x1), y1, color);
}

void finevol_bar_rest(uint32_t x0, uint32_t y0, uint32_t x1, uint32_t y1, uint32_t color)
{
    lcd_fill_rect_rounded(bar_end(x0 - 1) + 1, y0, x1, y1, color);
}
