/* volts: battery voltage ("7.92") in the status row, toggleable to stock battery bars.
 *
 * status_bar_paint's icon draw comes here with its colour already chosen (red when the stock icon would be
 * empty). In Volts mode (default, radio_settings[0x40] != 1) it draws the voltage text and volts_poll asks
 * for a repaint whenever the voltage moves by >= 20 mV. In Bars mode (radio_settings[0x40] == 1) it passes
 * through to stock lcd_draw_bitmap_1bpp.
 *
 * Menu -> Settings -> Radio Set -> Display Func gets an extra row ("Batt: Volts" / "Batt: Bars") at the
 * bottom; pressing Enter toggles radio_settings[0x40] and persists it via settings_save_nand(). */
#include "fw.h"

#define BATT_MODE_OFF 0x40u                 /* spare radio_settings byte: 0 = Volts (default), 1 = Bars */
#define NITEMS        16u                   /* stock Display Func has 14 rows (<= 15 + ours) */
#define WIDTH         19                    /* the text's last column is x 0x9F, the screen edge */
#define STEP          2                     /* 20 mV: hides the last digit's flicker */

struct state {
    uint16_t    shown;                      /* 10 mV units; not initialised: the first paint sets it */
    uint8_t     my_row;
    const char *items[NITEMS];
};
#define S ((struct state *)MOD_RAM)
_Static_assert(sizeof(struct state) <= MOD_RAM_SIZE, "struct state doesn't fit MOD_RAM");

static const char LBL_VOLTS[] = "Batt: Volts";
static const char LBL_BARS[]  = "Batt: Bars";

/* chained menu hooks: next mod on the same site, or the stock function */
void volts_next_l4_top(void);
void volts_next_l4_enter(uint32_t node, uint32_t redraw);

static int bars_mode(void) { return radio_settings[BATT_MODE_OFF] == 1u; }

/* status_bar_paint: lcd_draw_bitmap_1bpp(0x8C, 2, icon) */
void volts_paint(uint32_t x, uint32_t y, uint32_t icon)
{
    if (bars_mode()) {
        lcd_draw_bitmap_1bpp(x, y, icon);
        return;
    }
    uint32_t v = battery_10mv;
    char s[5];
    S->shown = (uint16_t)v;
    if (v > 999)
        v = 999;
    s[0] = (char)('0' + v / 100);
    s[1] = '.';
    s[2] = (char)('0' + v / 10 % 10);
    s[3] = (char)('0' + v % 10);
    s[4] = 0;
    lcd_draw_text(x, y + 1, WIDTH, 9, 8, s, 0, 0xFF);
}

/* battery_monitor_step: battery_icon_level_update(), right after each new battery_10mv */
void volts_poll(void)
{
    battery_icon_level_update();
    if (bars_mode())
        return;
    int d = (int)battery_10mv - (int)S->shown;
    if ((d >= STEP || d <= -STEP) && screen_id < 0x0D)
        app_event_post(1);                  /* status row: battery */
}

static int is_our_menu(void)
{
    uint32_t row = S->my_row;
    if (row >= NITEMS || (uintptr_t)list_items < 0x20000000u)
        return 0;
    const char *p = list_items[row];
    return p == LBL_VOLTS || p == LBL_BARS;
}

/* menu_L4_show (Radio Set submenus tail) -> menu_list_top_update:
 * append "Batt: Volts" / "Batt: Bars" to Settings -> Radio Set -> Display Func (menu_path[2] == 1). */
void volts_l4_top(void)
{
    uint32_t n = list_count;
    if (menu_path[2] == 1u && n < NITEMS && list_items) {
        for (uint32_t i = 0; i < n; i++)
            S->items[i] = list_items[i];
        S->my_row = (uint8_t)n;
        S->items[n] = bars_mode() ? LBL_BARS : LBL_VOLTS;
        list_items = S->items;
        list_count = n + 1u;
    }
    volts_next_l4_top();
}

/* menu_L4_enter -> menu_goto_node(0x1C, 1): toggle Volts/Bars in place and persist to NAND. */
void volts_l4_enter(uint32_t node, uint32_t redraw)
{
    if (!is_our_menu() || list_cursor != S->my_row) {
        volts_next_l4_enter(node, redraw);
        return;
    }
    uint8_t m = bars_mode() ? 0u : 1u;
    radio_settings[BATT_MODE_OFF] = m;
    const char *lbl = m ? LBL_BARS : LBL_VOLTS;
    S->items[S->my_row] = lbl;
    ((const char **)list_items)[S->my_row] = lbl;
    settings_save_nand();
    app_event_post(0x607E5);                /* in-place menu redraw */
}
