/* dmrmodem: raw DMR bursts between the baseband and the host (OVERVIEW.md here).
 *
 * RX: every burst the baseband reports goes to a RAM ring. TX: the host fills the same ring with bursts;
 * dm_key starts a stock data call whose bursts come from there. The host reaches it over the USB debug
 * channel, so there is no USB code here.
 *
 * Nothing changes unless the host keeps `lease` ahead of OSTime: without it all hooks are stock. */
#include "fw.h"

#define RING 256u                           /* power of two. Records: RX [cc][prop][len][data], TX [type][len][data] */
#define DATA_MAX 24u                        /* rate 1 block */
#define MAGIC 0x314D4D44u                   /* "DMM1", written by the host after it cleared the slice */
#define LEASE_MAX 2000u                     /* 10 s: a longer lease is garbage or from before a reboot */

struct dm {
    uint32_t magic;
    volatile uint32_t lease;                /* OSTime until which the host is in charge */
    volatile uint32_t rx_wr;                /* the counters are free-running byte offsets into ring; the host keeps its own rx_rd */
    volatile uint32_t tx_rd, tx_wr;         /* the host owns tx_wr */
    volatile uint8_t  armed, active, eot, mine;
    volatile uint8_t  hide;                 /* 1 = data bursts don't reach the stock text code */
    volatile uint8_t  total;                /* bursts in this call: the TX slot interrupt unkeys after them */
    volatile uint8_t  tx_hold;              /* host: the ring holds a call to send, record nothing */
    volatile uint8_t  pad;
    volatile uint16_t underruns, pad2;
    volatile uint8_t  ring[RING];
};
#define D ((struct dm *)MOD_RAM)
_Static_assert(sizeof(struct dm) == 32 + RING && sizeof(struct dm) <= MOD_RAM_SIZE, "RAM slice, host layout");

static int host_on(void)
{
    return D->magic == MAGIC && D->lease - OSTime - 1u < LEASE_MAX;
}

/* Called by the host (debug channel, p3); must stay the first function. Returns 0 = call queued. */
uint32_t dm_key(uint32_t dst_bcd, uint32_t group)
{
    struct dm *d = D;
    uint8_t kind = group ? 0xFE : 0xFF;
    if (!host_on())
        return 1;
    if (rf_tx_active || d->active)
        return 2;
    if (!chan_is_digital())
        return 3;
    if (d->tx_rd == d->tx_wr)
        return 4;
    dmr_rx_quiesce();
    dmr_bb_wait_idle();
    dmr_msg_call_kind = 1;
    dmr_msg_retries = 0;                    /* the host does its own resends */
    dmr_msg_group = 0;
    sct_op_dispatch(1, 4, 0, &dst_bcd, 4);
    sct_op_dispatch(1, 0x13, 0, &kind, 1);
    d->armed = 1;
    dmr_bb_cmd_enqueue(0, 2, 4, 0);
    return 0;
}

/* sct_rx_field_dispatch -> sct_data_frame_store: a burst is in sct_data_latched */
void dm_rx_store(void)
{
    struct dm *d = D;
    if (host_on()) {
        uint32_t t = sct_data_latched[0] & 15u;
        if (!d->tx_hold) {
            uint32_t w = d->rx_wr, n = sct_data_latched[1];
            if (n > DATA_MAX)
                n = DATA_MAX;
            if ((sct_data_latched[0] & 0x2Fu) == 9)
                n = 0;                      /* idle: always the same content */
            d->ring[w++ % RING] = sct_ev_dmr_cc;
            d->ring[w++ % RING] = sct_data_latched[0];
            d->ring[w++ % RING] = (uint8_t)n;
            for (uint32_t i = 0; i < n; i++)
                d->ring[w++ % RING] = sct_data_latched[2 + i];
            d->rx_wr = w;
        }
        if (d->hide && (t == 6 || t == 7 || t == 8 || t == 10)) {
            sct_evt_mask &= ~0x40u;         /* what the stock store does last; no text, popup or answer */
            return;
        }
    }
    sct_data_frame_store();
}

static void send_next(struct dm *d)
{
    uint32_t rd = d->tx_rd;
    if (rd != d->tx_wr) {
        uint8_t f[2 + DATA_MAX];            /* on the stack is fine: the call returns after the chip's ack */
        uint32_t n = d->ring[(rd + 1) % RING];
        if (n > DATA_MAX)
            n = DATA_MAX;
        for (uint32_t i = 0; i < n + 2; i++)
            f[i] = d->ring[rd++ % RING];
        f[1] = (uint8_t)n;
        sct_set_digc_data_frame(f);
        d->tx_rd = rd;
        return;
    }
    if (!d->eot)
        d->underruns++;
    d->active = 0;                          /* nothing sent: the chip drains, reports idle, stock unkeys */
}

/* sct_dmr_data_start -> dmr_data_tx_start: the carrier is up, first burst */
void dm_tx_start(void)
{
    struct dm *d = D;
    if (!host_on() || !d->armed) {
        if (d->magic == MAGIC)
            d->armed = d->active = d->mine = 0;
        dmr_data_tx_start();
        return;
    }
    uint32_t mode = 2;
    d->armed = 0;
    d->active = d->mine = 1;
    dmr_data_tx_block = 0;
    dmr_tx_slot_setup();
    sct_set_work_mode(&mode);
    dmr_tx_bursts = d->total;
    sct_status_publish(&dmr_link_state);
    send_next(d);
}

/* sct_dmr_tx_next -> sct_tx_queue_step: the baseband took a burst and wants the next */
void dm_tx_next(void)
{
    struct dm *d = D;
    if (d->magic == MAGIC && d->active) {
        if (dmr_call_type == 4) {
            send_next(d);
            return;
        }
        d->active = 0;
    }
    sct_tx_queue_step();
}

/* dmr_rx_event_sm, end of a data call -> evt_enqueue(0x59 / 0x5B): same clean-up without the "sent" popup */
void dm_sent(uint32_t ev)
{
    struct dm *d = D;
    if (d->magic == MAGIC && d->mine) {
        d->mine = 0;
        ev = 0x5A;                          /* p11: dmr_msg_call_kind = 0, dmr_state_clear */
    }
    evt_enqueue(ev);
}
