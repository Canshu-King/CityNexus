#include <assert.h>
#include <stdio.h>
#include "journey_model.h"
static unsigned downs;
static unsigned shorts;
static void samples(eg_wake_button *b,uint16_t start,unsigned ms,uint8_t down){
    for(unsigned j=0;j<=ms;j+=10){
        uint8_t e=eg_wake_step(b,(uint16_t)(start+j),down);
        if(e==EG_KEY_LONG)++downs;
        if(e==EG_KEY_SHORT)++shorts;
    }
}
int main(void){
    eg_wake_button key={0};
    eg_rx rx={0};
    uint8_t frame[20],v=0;unsigned j;
    samples(&key,0,20,1);samples(&key,30,30,0);assert(!downs&&!shorts&&!key.count);
    samples(&key,100,50,1);samples(&key,160,40,0);assert(!downs&&shorts==1&&!key.count);
    samples(&key,400,790,1);assert(!downs&&shorts==1);
    samples(&key,1200,0,1);assert(downs==1&&shorts==1&&key.count==1);
    samples(&key,1210,4000,1);assert(downs==1&&shorts==1);
    samples(&key,5220,40,0);assert(downs==1&&shorts==1);
    samples(&key,5300,300,1);samples(&key,5610,30,0);assert(downs==1&&shorts==2);
    /* Release at 790ms: debounce delay cannot turn a short press into a wake. */
    samples(&key,6000,780,1);samples(&key,6790,70,0);assert(downs==1&&shorts==3);
    /* Millisecond and event-counter wrap. */
    key.count=65535u;
    samples(&key,65200u,880,1);assert(downs==2&&shorts==3&&key.count==0);
    samples(&key,(uint16_t)(65200u+900u),40,0);assert(downs==2&&shorts==3);
    key.count=0x1267u;
    eg_wake_bytes(&key,frame+5);eg_finish_frame(frame,EG_WAKE_STATUS,2u,0x84u);
    assert(frame[0]==0xa5u&&frame[1]==0x5au);
    assert(frame[2]==2u&&frame[3]==0x36u&&frame[4]==0x84u&&frame[5]==0x67u&&frame[6]==0x12u);
    for(j=0;j<8;j++)v=eg_receive(&rx,frame[j]);assert(v==1);
    frame[6]^=0x1u;
    for(j=0;j<8;j++)v=eg_receive(&rx,frame[j]);assert(v==2);
    eg_finish_frame(frame,EG_WAKE_GET,0u,0x0fu);
    for(j=0;j<6;j++)v=eg_receive(&rx,frame[j]);assert(v==1&&rx.body[0]==0u&&rx.body[1]==0x35u&&rx.body[2]==0x0fu);
    puts("PASS: wake K1 short/long mutual exclusion, 800ms, debounce, prolonged hold, rearm, wrap, poll and reply seq/CRC");
    return 0;
}
