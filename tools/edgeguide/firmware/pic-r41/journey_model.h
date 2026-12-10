#ifndef EDGEGUIDE_PIC_R3_MODEL_H
#define EDGEGUIDE_PIC_R3_MODEL_H
#include <stdint.h>
#define EG_MAX_SEC 604800UL
#define EG_UNKNOWN 0xffffffffUL
#define EG_MAX_PAYLOAD 14u
#define EG_SYNC 0x31u
#define EG_ACK 0x32u
#define EG_STATUS 0x33u
#define EG_GET_STATUS 0x34u
#define EG_WAKE_GET 0x35u
#define EG_WAKE_STATUS 0x36u
#define EG_KEY_NONE 0u
#define EG_KEY_SHORT 1u
#define EG_KEY_LONG 2u
#define EG_WAKE_HOLD_MS 800u
#define EG_KEY_DEBOUNCE_MS 30u
typedef struct {
    uint16_t raw_since, held_since, count;
    uint8_t raw, stable, fired;
} eg_wake_button;
#define EG_APPLIED 0u
#define EG_INVALID 1u
#define EG_TAG_CONFLICT 2u
#define EG_STALE_TAG 3u
#define EG_HAS_PLAN 1u
#define EG_RISK 2u
#define EG_MUTED 4u
#define EG_PROTECTED 8u
typedef struct {
    uint32_t tag, depart_original, next_original, depart_remaining, next_remaining;
    uint32_t retired[4];
    uint8_t protect, muted, button_count, retired_slot;
} eg_plan;
typedef struct {
    uint8_t head, used, body[EG_MAX_PAYLOAD+4u];
} eg_rx;
static uint8_t eg_crc(const uint8_t *p, uint8_t n) {
    uint8_t c=0,i;
    while(n--) {
        c^=*p++;
        for(i=0;i<8u;i++) c=(uint8_t)((c&0x80u)?((unsigned int)c<<1)^7u:((unsigned int)c<<1));
    }
    return c;
}
static uint32_t eg_read32(const uint8_t *p) {
    return (uint32_t)p[0]|((uint32_t)p[1]<<8)|((uint32_t)p[2]<<16)|((uint32_t)p[3]<<24);
}
static void eg_put32(uint8_t *p,uint32_t v) {
    p[0]=(uint8_t)v;p[1]=(uint8_t)(v>>8);p[2]=(uint8_t)(v>>16);p[3]=(uint8_t)(v>>24);
}
static uint8_t eg_valid_time(uint32_t t) { return t<=EG_MAX_SEC || t==EG_UNKNOWN; }
static uint8_t eg_apply(eg_plan *p,const uint8_t *wire) {
    uint32_t tag=eg_read32(wire),depart=eg_read32(wire+4),next=eg_read32(wire+8);
    uint8_t i,protect=wire[12];
    if (!tag || !eg_valid_time(depart) || !eg_valid_time(next) || protect>1u ||
        (depart!=EG_UNKNOWN && next!=EG_UNKNOWN && next<depart)) return EG_INVALID;
    if (p->tag==tag) {
        return (p->depart_original==depart && p->next_original==next && p->protect==protect)?EG_APPLIED:EG_TAG_CONFLICT;
    }
    for(i=0;i<4u;i++) if(p->retired[i]==tag) return EG_STALE_TAG;
    if(p->tag) {p->retired[p->retired_slot]=p->tag;p->retired_slot=(p->retired_slot+1u)&3u;}
    p->tag=tag;p->depart_original=p->depart_remaining=depart;
    p->next_original=p->next_remaining=next;p->protect=protect;p->muted=0;
    return EG_APPLIED;
}
static uint8_t eg_flags(const eg_plan *p) {
    if(!p->tag) return 0;
    return EG_HAS_PLAN | (p->depart_remaining==0u?EG_RISK:0u)
        | (p->muted?EG_MUTED:0u) | (p->protect?EG_PROTECTED:0u);
}
static void eg_tick_second(eg_plan *p) {
    if(!p->tag) return;
    if(p->depart_remaining!=EG_UNKNOWN && p->depart_remaining) --p->depart_remaining;
    if(p->next_remaining!=EG_UNKNOWN && p->next_remaining) --p->next_remaining;
}
static void eg_confirm(eg_plan *p) {
    if((eg_flags(p)&EG_RISK) && !p->muted) {p->muted=1; ++p->button_count;}
}
static void eg_status(const eg_plan *p,uint8_t *wire) {
    eg_put32(wire,p->tag);
    eg_put32(wire+4,p->tag?p->depart_remaining:EG_UNKNOWN);
    eg_put32(wire+8,p->tag?p->next_remaining:EG_UNKNOWN);
    wire[12]=eg_flags(p);wire[13]=p->button_count;
}
static void eg_reset_rx(eg_rx *r) {r->head=0;r->used=0;}
/* 0=incomplete, 1=valid complete, 2=bad CRC. Retain body for caller. */
static uint8_t eg_receive(eg_rx *r,uint8_t b) {
    uint8_t n;
    if(!r->head) {if(b==0xa5u) r->head=1; return 0;}
    if(r->head==1u) {r->head=(b==0x5au)?2u:(b==0xa5u?1u:0u); return 0;}
    if(!r->used && b>EG_MAX_PAYLOAD) {eg_reset_rx(r); if(b==0xa5u) r->head=1;return 0;}
    r->body[r->used++]=b;
    n=r->body[0]+4u;
    if(r->used<n) return 0;
    eg_reset_rx(r);
    return eg_crc(r->body,n-1u)==r->body[n-1u]?1u:2u;
}
static void eg_reply_ack(const eg_rx *r,uint8_t result,const eg_plan *plan,uint8_t *wire) {
    uint8_t j;
    for(j=0;j<4u;j++) wire[j]=r->body[3u+j];
    wire[4]=result;wire[5]=eg_flags(plan);
}
/* Samples use an unsigned 16-bit millisecond clock, including timer wrap. */
static uint8_t eg_wake_step(eg_wake_button *b,uint16_t now,uint8_t down) {
    uint16_t elapsed;
    if(down!=b->raw){b->raw=down;b->raw_since=now;}
    if(b->raw!=b->stable && (uint16_t)(now-b->raw_since)>=EG_KEY_DEBOUNCE_MS){
        b->stable=b->raw;
        if(b->stable){b->held_since=b->raw_since;b->fired=0;}
        else if(!b->fired) {
            elapsed=(uint16_t)(b->raw_since-b->held_since);
            if(elapsed<EG_WAKE_HOLD_MS)return EG_KEY_SHORT;
            b->fired=1;++b->count;return EG_KEY_LONG;
        }
    }
    if(b->stable && b->raw && !b->fired && (uint16_t)(now-b->held_since)>=EG_WAKE_HOLD_MS){
        b->fired=1;++b->count;return EG_KEY_LONG;
    }
    return EG_KEY_NONE;
}
static void eg_finish_frame(uint8_t *frame,uint8_t type,uint8_t len,uint8_t seq) {
    frame[0]=0xa5u;frame[1]=0x5au;frame[2]=len;frame[3]=type;frame[4]=seq;
    frame[5u+len]=eg_crc(frame+2,len+3u);
}
static void eg_wake_bytes(const eg_wake_button *b,uint8_t *wire) {
    wire[0]=(uint8_t)b->count; wire[1]=(uint8_t)(b->count>>8);
}
#endif
