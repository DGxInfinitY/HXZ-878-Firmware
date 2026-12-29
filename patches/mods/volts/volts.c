/* volts: battery voltage ("7.92") in the status row instead of the battery icon.
 *
 * status_bar_paint's icon draw comes here with its colour already chosen (red when the stock icon would be
 * empty). Stock repaints the icon only when its level changes, so the battery poll also asks for a repaint
 * when the voltage has moved. */
#include "fw.h"

struct state { uint16_t shown; };           /* 10 mV units; not initialised: the first paint sets it */
#define S ((volatile struct state *)MOD_RAM)

#define WIDTH 19                            /* the text's last column is x 0x9F, the screen edge */
#define STEP  2                             /* 20 mV: hides the last digit's flicker */

/* status_bar_paint: lcd_draw_bitmap_1bpp(0x8C, 2, icon) */
void volts_paint(uint32_t x, uint32_t y)
{
    uint32_t v = battery_10mv;
    char s[5];
    S->shown = v;
    if (v > 999)
        v = 999;
    s[0] = '0' + v / 100;
    s[1] = '.';
    s[2] = '0' + v / 10 % 10;
    s[3] = '0' + v % 10;
    s[4] = 0;
    lcd_draw_text(x, y + 1, WIDTH, 9, 8, s, 0, 0xFF);
}

/* battery_monitor_step: battery_icon_level_update(), right after each new battery_10mv */
void volts_poll(void)
{
    battery_icon_level_update();
    int d = battery_10mv - S->shown;
    if ((d >= STEP || d <= -STEP) && screen_id < 0x0D)
        app_event_post(1);                  /* status row: battery */
}
