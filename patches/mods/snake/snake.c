/* snake: the game. Hold # for more than 5 s in standby.
 *
 * Keys:  knob clockwise / Down = turn right, knob counter-clockwise / Up = turn left, both as the snake
 *        sees it; Exit leaves; Menu starts again after a game over. PTT leaves and transmits.
 * Tasks: p14 (snake_tick, after encoder_poll) times the # key and is the only writer of the game state;
 *        p10 (snake_key) opens, closes and queues turns; p12 (snake_render) draws. p10 and p12 preempt
 *        p14, never the reverse, so flags are enough and nothing locks.
 * The radio is left alone: it keeps receiving, and any stock screen (a call, a menu) ends the game.
 * RAM: one boot-RAM slice (dead AppTaskStart stack). It is zeroed at boot, which is the closed state. */
#include "fw.h"

#define SCREEN    0x22u          /* the one screen ID a mod may use (OVERVIEW "Mods", scope.c) */
#define W         20
#define H         14
#define CELLS     (W * H)
#define PX        8              /* cell size; the field is y 16..127, the score line above it */
#define TOP       16
#define START_LEN 3
#define HOLD      1000u          /* OSTime ticks of 5 ms */
#define OVER_IDLE 6000u          /* game over left alone: back to standby after 30 s */
#define NONE      0xFFFFu
#define QUEUE     2u             /* turns waiting, so two quick ones make a U-turn */
#define POST_BIT  0x40000000u    /* app_event_post: "game changed" */

#define KEY_HASH  0x0C
#define KEY_MENU  0x0D
#define KEY_EXIT  0x0E
#define KEY_UP    0x0F
#define KEY_DOWN  0x10
#define KNOB_CW   0x11
#define KNOB_CCW  0x12

enum { OFF, START, PLAY, OVER };
enum { ASK_NONE, ASK_OPEN, ASK_CLOSE };
enum { D_FULL = 1, D_STEP = 2 };
enum { H_UP, H_TIMING, H_DONE };

struct state {
    volatile uint8_t mode, dirty, ask;
    uint8_t  held;                /* H_*: # key, H_DONE until it is released */
    volatile uint8_t turns[4];    /* +1 right, +3 left (mod 4); ring, wr by p10, rd by p14 */
    volatile uint8_t t_wr, t_rd;
    uint8_t  dir;                 /* 0 up, 1 right, 2 down, 3 left */
    uint8_t  pad;
    uint16_t head, tail, food, len;   /* cells are y * W + x */
    uint16_t first;               /* ring index of the direction that leads from the tail to the next cell */
    uint16_t erase;               /* cell the last step freed, or NONE */
    uint16_t best, pad2;          /* longest snake since power-on */
    uint32_t hold_t, step_t, rng;
    uint8_t  body[CELLS / 4];     /* 2 bits per segment: its direction to the next one, tail to head */
};
#define S ((struct state *)MOD_BOOT_RAM)
_Static_assert(sizeof(struct state) <= MOD_BOOT_RAM_SIZE, "struct state doesn't fit the boot-RAM slice");
/* layout used by mod.py's test */
_Static_assert(__builtin_offsetof(struct state, head) == 12 && __builtin_offsetof(struct state, hold_t) == 28 &&
               __builtin_offsetof(struct state, body) == 40, "struct state layout changed: update mod.py");

/* chained hooks: the next mod's handler, or the stock function (modbuild.py "Hook chaining") */
extern void snake_next_key(void);
extern void snake_next_ptt(void);
extern void snake_next_render(void);

static int on(void) { return S->mode != OFF && screen_id == SCREEN; }

/* ---------------- game (task_p14) ---------------- */
static uint32_t seg_get(uint32_t i)
{
    i = (S->first + i) % CELLS;
    return S->body[i >> 2] >> (i & 3) * 2 & 3;
}

static void seg_set(uint32_t i, uint32_t d)
{
    i = (S->first + i) % CELLS;
    uint32_t sh = (i & 3) * 2;
    S->body[i >> 2] = (uint8_t)((S->body[i >> 2] & ~(3u << sh)) | d << sh);
}

static uint32_t next_cell(uint32_t c, uint32_t d)     /* NONE = into the wall */
{
    uint32_t x = c % W;
    switch (d) {
    case 0:  return c >= W ? c - W : NONE;
    case 1:  return x < W - 1 ? c + 1 : NONE;
    case 2:  return c < CELLS - W ? c + W : NONE;
    default: return x ? c - 1 : NONE;
    }
}

static void place_food(void)
{
    uint8_t used[(CELLS + 7) / 8];
    for (uint32_t i = 0; i < sizeof used; i++) used[i] = 0;
    uint32_t c = S->tail;
    for (uint32_t i = 0; ; i++) {
        used[c >> 3] |= (uint8_t)(1u << (c & 7));
        if (i + 1 >= S->len) break;
        c = next_cell(c, seg_get(i));
    }
    uint32_t r = S->rng;
    r ^= r << 13; r ^= r >> 17; r ^= r << 5;
    S->rng = r;
    r %= CELLS - S->len;                          /* the r-th free cell; the caller made sure there is one */
    for (c = 0; ; c++)
        if (!(used[c >> 3] >> (c & 7) & 1) && r-- == 0)
            break;
    S->food = (uint16_t)c;
}

static void new_game(void)
{
    S->rng = (OSTime * 2654435761u ^ S->hold_t ^ S->rng) | 1u;
    S->t_rd = S->t_wr;
    S->first = 0;
    S->len = START_LEN;
    S->dir = 1;
    S->tail = (H / 2) * W + 4;
    S->head = S->tail + START_LEN - 1;
    for (uint32_t i = 0; i < START_LEN - 1; i++) seg_set(i, 1);
    S->erase = NONE;
    place_food();
    S->step_t = OSTime;
    S->mode = PLAY;
    S->dirty = D_FULL;
}

static void game_over(void)
{
    if (S->len > S->best) S->best = S->len;
    S->mode = OVER;
    S->dirty = D_FULL;
}

static void step(void)
{
    if (S->t_rd != S->t_wr) {
        S->dir = (S->dir + S->turns[S->t_rd & 3]) & 3;
        S->t_rd++;
    }
    uint32_t n = next_cell(S->head, S->dir), eat = n == S->food;
    uint32_t c = S->tail, hit = n == NONE;
    for (uint32_t i = 0; i + 1 < S->len; i++) {   /* the head itself can't be hit */
        if (c == n && (i || eat)) hit = 1;        /* the tail cell is free by the time the head is there */
        c = next_cell(c, seg_get(i));
    }
    if (hit) { game_over(); return; }
    seg_set(S->len - 1u, S->dir);
    S->head = (uint16_t)n;
    if (eat) {
        S->erase = NONE;
        S->len++;
        if (S->len == CELLS) { game_over(); return; }
        place_food();
    } else {
        S->erase = S->tail;
        S->tail = (uint16_t)next_cell(S->tail, seg_get(0));
        S->first = (uint16_t)((S->first + 1) % CELLS);
    }
    S->dirty |= S->dirty ? D_FULL : D_STEP;       /* last step not drawn yet: repaint everything */
}

/* Let p10 open or close the game: screen changes belong to the key task. */
static void ask(uint32_t what)
{
    S->ask = (uint8_t)what;
    key_post_code = what == ASK_OPEN ? KEY_HASH : KEY_EXIT;
    key_post_wait();                              /* returns when p10 is done */
    S->ask = ASK_NONE;                            /* p10 never got it (stock drops keys on some screens) */
}

static void time_hash_key(void)
{
    if (key_matrix_now != KEY_HASH || rf_tx_active) {     /* while transmitting # is a DTMF digit */
        S->held = H_UP;
    } else if (S->held == H_UP) {
        S->held = H_TIMING;
        S->hold_t = OSTime;
    } else if (S->held == H_TIMING && OSTime - S->hold_t > HOLD) {
        S->held = H_DONE;
        /* standby, or the zone list that the press itself opened; not with the keypad locked */
        if ((screen_id == 0 || screen_id == 0x0F) && !factory_test_mode && !scan_mode && !radio_settings[0x4E])
            ask(ASK_OPEN);
    }
}

void snake_tick(void)
{
    encoder_poll();
    time_hash_key();
    if (S->mode == OFF) return;
    if (screen_id != SCREEN) { S->mode = OFF; return; }   /* stock took the screen */
    uint32_t t = OSTime - S->step_t;
    if (popup_id) {                               /* a stock popup covers the field: pause */
        S->step_t = OSTime;
        return;
    }
    if (S->mode == START) {
        new_game();
    } else if (S->mode == PLAY) {
        uint32_t len = S->len / 4u;
        if (t >= (len < 22 ? 36 - len : 14)) {    /* 180 ms per cell, down to 70 ms */
            S->step_t = OSTime;
            ui_activity_wake();                   /* no key for a while must not switch the backlight off */
            step();
        }
    } else if (t > OVER_IDLE) {
        ask(ASK_CLOSE);
        return;
    }
    if (S->dirty) app_event_post(POST_BIT);
}

/* ---------------- keys (task_p10) ---------------- */
static void close_game(void)
{
    screen_id = 0;
    S->mode = OFF;
    ui_fg_color = 0;                              /* as stock's own way back to standby */
    ui_bg_color = 0xFFFF;
    app_event_post(0xFFFFFFFFu);
}

static void open_game(void)
{
    quick_picker_close();                         /* no-op unless the zone list is up */
    if (screen_id != 0 || rf_tx_active) return;   /* it can also return to a running DMR call */
    ui_activity_wake();
    S->dirty = 0;
    S->mode = START;
    screen_id = SCREEN;
}

static void turn(uint32_t by)
{
    if (S->mode == PLAY && (uint8_t)(S->t_wr - S->t_rd) < QUEUE) {
        S->turns[S->t_wr & 3] = (uint8_t)by;
        S->t_wr++;
    }
}

void snake_key(void)
{
    uint32_t a = S->ask, k = key_code;
    if (a && k == (a == ASK_OPEN ? KEY_HASH : KEY_EXIT)) {
        S->ask = ASK_NONE;
        if (a == ASK_OPEN) open_game();
        else if (on()) close_game();
        return;
    }
    if (!on()) {
        snake_next_key();
        return;
    }
    ui_activity_wake();
    switch (k) {
    case KEY_UP:   if (!key_long_press) turn(3); break;   /* a held key repeats with key_long_press set */
    case KEY_DOWN: if (!key_long_press) turn(1); break;
    case KNOB_CCW: turn(3); break;
    case KNOB_CW:  turn(1); break;
    case KEY_MENU: if (S->mode == OVER && !key_long_press) S->mode = START; break;
    case KEY_EXIT: close_game(); break;
    default: break;
    }
}

void snake_ptt(void)
{
    if (on()) close_game();
    snake_next_ptt();
}

/* ---------------- display (task_p12, lcd_bus_sem held) ---------------- */
#define GPIOB_BSRR (*(volatile uint32_t *)0x40010C10)
#define GPIOB_BRR  (*(volatile uint32_t *)0x40010C14)
#define GPIOE_ODR  (*(volatile uint32_t *)0x4001180C)

static void px_byte(uint32_t b)
{
    GPIOE_ODR = (GPIOE_ODR & 0x807Fu) | (b << 7);
    GPIOB_BRR = 1u << 13;             /* WR pulse */
    GPIOB_BSRR = 1u << 13;
}

static void fill(uint32_t x0, uint32_t y0, uint32_t x1, uint32_t y1, uint32_t c)
{
    lcd_set_window(x0, y0, x1, y1);
    lcd_write_cmd(0x2C);
    GPIOB_BRR = 1u << 12;             /* CS low */
    GPIOB_BSRR = 1u << 10;            /* D/CX = data */
    for (uint32_t n = (x1 - x0 + 1) * (y1 - y0 + 1); n; n--) {
        px_byte(c >> 8);
        px_byte(c & 0xFF);
    }
    GPIOB_BSRR = 1u << 12;
}

#define C_FIELD 0x0000u
#define C_BAR   0x0010u
#define C_BODY  0x07E0u
#define C_HEAD  0xFFE0u
#define C_FOOD  0xF800u

static void cell(uint32_t c, uint32_t color)
{
    if (c >= CELLS) return;                       /* only if p14 was preempted mid-step; it posts again */
    uint32_t x = c % W * PX, y = TOP + c / W * PX;
    fill(x, y, x + PX - 2, y + PX - 2, color);    /* 1 px gap keeps neighbouring coils apart */
}

static void text(uint32_t y, const char *s, uint32_t bg)
{
    uint16_t f = ui_fg_color, b = ui_bg_color;
    fill(0, y, 159, y + 15, bg);
    ui_fg_color = 0xFFFF;
    ui_bg_color = (uint16_t)bg;
    lcd_text_centered(0, 159, (int)y, 16, s, 0);
    ui_fg_color = f;
    ui_bg_color = b;
}

static char *put(char *p, const char *s) { while (*s) *p++ = *s++; return p; }

static char *put_num(char *p, uint32_t v)
{
    if (v >= 100) *p++ = (char)('0' + v / 100);
    if (v >= 10) *p++ = (char)('0' + v / 10 % 10);
    *p++ = (char)('0' + v % 10);
    return p;
}

static void draw_score(void)
{
    char b[24], *p = put_num(put(b, "Score "), S->len - START_LEN);
    if (S->best > START_LEN) p = put_num(put(p, "  Best "), S->best - START_LEN);
    *p = 0;
    text(0, b, C_BAR);
}

static void draw_all(void)
{
    fill(0, TOP, 159, 127, C_FIELD);
    draw_score();
    uint32_t c = S->tail;
    for (uint32_t i = 0; i + 1 < S->len; i++) {
        cell(c, C_BODY);
        c = next_cell(c, seg_get(i));
    }
    cell(S->head, C_HEAD);
    if (S->len < CELLS) cell(S->food, C_FOOD);
    if (S->mode == OVER) {
        text(48, S->len < CELLS ? "GAME OVER" : "YOU WIN!", C_BAR);
        text(64, "Menu: play again", C_BAR);
    }
}

void snake_render(void)
{
    if (!on() || popup_id) {
        if (on()) S->dirty |= D_FULL;             /* repaint after the popup; snake_tick posts it */
        snake_next_render();
        return;
    }
    uint8_t e, d = S->dirty;
    if (S->mode == START) return;                 /* no game to draw yet: snake_tick posts the first frame */
    S->dirty = 0;
    if (disp_dirty_bits & 0x80000000u) d |= D_FULL;
    OSSemPend(lcd_bus_sem, 0, &e);
    if (d & D_FULL) {
        draw_all();
    } else if (d & D_STEP) {
        if (S->erase != NONE) cell(S->erase, C_FIELD);
        else { draw_score(); cell(S->food, C_FOOD); }
        cell(next_cell(S->head, (S->dir + 2u) & 3), C_BODY);
        cell(S->head, C_HEAD);
    }
    OSSemPost(lcd_bus_sem);
    disp_dirty_bits = 0;
}
