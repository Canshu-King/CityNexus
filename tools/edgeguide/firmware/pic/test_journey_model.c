#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "journey_model.h"

static void make_sync(uint8_t *raw,uint8_t seq,uint32_t tag,uint32_t depart,uint32_t next,uint8_t protect) {
    raw[0]=0xa5u;raw[1]=0x5au;raw[2]=13u;raw[3]=EG_SYNC;raw[4]=seq;
    eg_put32(raw+5,tag);eg_put32(raw+9,depart);eg_put32(raw+13,next);raw[17]=protect;
    raw[18]=eg_crc(raw+2,16u);
}
static uint8_t feed(eg_rx *r,const uint8_t *p,uint8_t n) {
    uint8_t i,v=0;for(i=0;i<n;i++) v=eg_receive(r,p[i]);return v;
}
int main(void) {
    eg_plan p={0};
    eg_rx r={0};
    uint8_t in[19],out[14],ack[6];
    const uint8_t crc_pattern[]="123456789";
    const uint8_t noise[3]={0x00,0xa5,0xa5};
    assert(eg_crc(crc_pattern,9u)==0xf4u);
    eg_status(&p,out);assert(eg_read32(out)==0 && eg_read32(out+4)==EG_UNKNOWN && eg_read32(out+8)==EG_UNKNOWN && out[12]==0 && out[13]==0);
    make_sync(in,7,0x72653412u,2,120,1);
    feed(&r,noise,3);assert(feed(&r,in,19)==1 && r.body[1]==EG_SYNC && r.body[2]==7);
    assert(eg_apply(&p,r.body+3)==EG_APPLIED);
    eg_reply_ack(&r,EG_APPLIED,&p,ack);
    assert(eg_read32(ack)==0x72653412u && ack[4]==EG_APPLIED && ack[5]==(EG_HAS_PLAN|EG_PROTECTED));
    eg_confirm(&p);assert(p.button_count==0);
    eg_tick_second(&p);assert(p.depart_remaining==1 && p.next_remaining==119);
    assert(eg_apply(&p,r.body+3)==EG_APPLIED && p.depart_remaining==1);
    eg_tick_second(&p);assert(eg_flags(&p)&EG_RISK);
    eg_confirm(&p);eg_confirm(&p);
    assert(eg_flags(&p)==(EG_HAS_PLAN|EG_RISK|EG_MUTED|EG_PROTECTED) && p.button_count==1);
    eg_status(&p,out);assert(eg_read32(out+4)==0 && eg_read32(out+8)==118 && out[13]==1);
    make_sync(in,8,0x72653412u,2,121,1);assert(feed(&r,in,19)==1 && eg_apply(&p,r.body+3)==EG_TAG_CONFLICT);
    make_sync(in,9,11u,60,100,0);in[11]^=0x01u;assert(feed(&r,in,19)==2 && p.tag==0x72653412u);
    make_sync(in,10,11u,60,50,0);assert(feed(&r,in,19)==1 && eg_apply(&p,r.body+3)==EG_INVALID);
    make_sync(in,11,11u,EG_MAX_SEC+1u,EG_UNKNOWN,0);assert(feed(&r,in,19)==1 && eg_apply(&p,r.body+3)==EG_INVALID);
    make_sync(in,12,11u,0,120,0);assert(feed(&r,in,19)==1 && eg_apply(&p,r.body+3)==EG_APPLIED);
    eg_confirm(&p);assert(p.button_count==2 && p.tag==11u && p.muted);
    make_sync(in,13,0x72653412u,2,120,1);assert(feed(&r,in,19)==1 && eg_apply(&p,r.body+3)==EG_STALE_TAG);
    make_sync(in,14,12u,EG_UNKNOWN,EG_UNKNOWN,0);assert(feed(&r,in,19)==1 && eg_apply(&p,r.body+3)==EG_APPLIED);
    eg_tick_second(&p);assert(eg_flags(&p)==EG_HAS_PLAN && p.depart_remaining==EG_UNKNOWN && p.next_remaining==EG_UNKNOWN);
    eg_status(&p,out);assert(eg_read32(out)==12u && out[13]==2);
    puts("PASS: CRC/framing; boot no sync; countdown; output flags; debounced key model; duplicate/conflict/retired tag; malformed payload; unknown clock.");
    return 0;
}
