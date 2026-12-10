#ifndef EDGEGUIDE_TERMINAL_KEYS_H
#define EDGEGUIDE_TERMINAL_KEYS_H
#include <stdint.h>

/* Shared numeric action contract, mirrored in ESP32 pic_business.c.
 * A bounded queue keeps order across the slow existing 1200-baud link.
 * Host must baseline before consuming and ACK the actual head id.
 */
#define EG_KEYS_GET 0x37u
#define EG_KEYS_STATUS 0x38u
#define EG_KEYS_QUEUE 8u
#define EG_KEYS_CAP_BASIC 1u
#define EG_KEYS_CAP_MATRIX 2u
#define EG_K1_SHORT 1u
#define EG_K1_LONG 2u
#define EG_K2_SHORT 3u
#define EG_K2_LONG 4u
#define EG_K3_SHORT 5u
#define EG_K3_LONG 6u
#define EG_K4_SHORT 7u
#define EG_K4_LONG 8u
#define EG_ALARM_ACK 9u
#define EG_MATRIX_FIRST 17u

typedef struct {
    uint8_t items[EG_KEYS_QUEUE],head,count,overflow;
    uint16_t id;
} eg_keys_queue;

static void eg_key_push(eg_keys_queue *q,uint8_t code) {
    if(q->count==EG_KEYS_QUEUE){q->overflow=1;return;}
    q->items[(q->head+q->count)&(EG_KEYS_QUEUE-1u)]=code;
    ++q->count;
}
static void eg_key_exchange(eg_keys_queue *q,uint8_t op,uint16_t ack,uint8_t caps,uint8_t *out) {
    if(op==0u) {q->id+=(uint16_t)q->count;q->head=0;q->count=0;q->overflow=0;}
    else if(op==1u && q->count && ack==q->id){
        q->head=(q->head+1u)&(EG_KEYS_QUEUE-1u);--q->count;++q->id;
    }
    out[0]=caps;out[1]=q->overflow;
    out[2]=(uint8_t)q->id;out[3]=(uint8_t)(q->id>>8);
    out[4]=q->count?q->items[q->head]:0u;
    /* Report overflow until a baseline; never replace an old head with a newer event. */
}
typedef struct {
    uint8_t raw,stable,fired;
    uint16_t raw_since,held_since;
} eg_matrix_key;
/* The input is 0 for released, 1..16 for one contact, 255 for ambiguity.
 * Multiple contacts cannot produce a shortcut or confirmation.
 */
static uint8_t eg_matrix_step(eg_matrix_key *k,uint16_t now,uint8_t value){
    if(value!=k->raw){k->raw=value;k->raw_since=now;}
    if(k->raw!=k->stable && (uint16_t)(now-k->raw_since)>=35u){
        k->stable=k->raw;
        if(!k->stable)k->fired=0;
        else if(k->stable==255u)k->fired=1;
        else if(!k->fired){
            k->fired=1;
            return (uint8_t)(EG_MATRIX_FIRST+k->stable-1u);
        }
    }
    return 0u;
}
/* R4.9: B and * distinguish tap/hold. Unassigned physical 3 and 9 are
 * suppressed; their unused wire codes carry the two hold events. */
static uint8_t eg_matrix_panel_step(eg_matrix_key *k,uint16_t now,uint8_t value) {
    uint8_t prior;
    if(value!=k->raw){k->raw=value;k->raw_since=now;}
    if(value==255u)k->fired=1;
    if(k->raw!=k->stable && (uint16_t)(now-k->raw_since)>=35u){
        prior=k->stable;
        k->stable=k->raw;
        if(!k->stable){
            uint8_t code=0;
            if(!k->fired && (prior==8u || prior==13u))
                code=(uint8_t)(EG_MATRIX_FIRST+prior-1u);
            k->fired=0;
            return code;
        }
        k->held_since=now;
        if(!k->fired && k->stable!=8u && k->stable!=13u){
            k->fired=1;
            if(k->stable!=3u && k->stable!=11u && k->stable!=255u)
                return (uint8_t)(EG_MATRIX_FIRST+k->stable-1u);
        }
    }
    if(!k->fired && k->raw==k->stable && (uint16_t)(now-k->held_since)>=700u){
        if(k->stable==8u){k->fired=1;return EG_MATRIX_FIRST+2u;}
        if(k->stable==13u){k->fired=1;return EG_MATRIX_FIRST+10u;}
    }
    return 0;
}
#endif
