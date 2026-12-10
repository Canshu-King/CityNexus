#include <assert.h>
#include <stdio.h>
#include "terminal_keys.h"

int main(void) {
    eg_keys_queue q={0};
    eg_matrix_key m={0};
    uint8_t out[5],i;
    eg_key_push(&q,EG_K1_LONG);
    eg_key_exchange(&q,0,0,1,out);
    assert(!out[4]&&!q.count&&q.id==1);
    eg_key_push(&q,EG_K2_SHORT);
    eg_key_push(&q,EG_K3_SHORT);
    eg_key_exchange(&q,2,0,1,out);
    assert(out[4]==EG_K2_SHORT&&out[2]==1);
    eg_key_exchange(&q,1,0,1,out);
    assert(out[4]==EG_K2_SHORT&&q.count==2);
    eg_key_exchange(&q,1,1,1,out);
    assert(out[4]==EG_K3_SHORT&&out[2]==2);
    eg_key_exchange(&q,1,1,1,out);
    assert(out[4]==EG_K3_SHORT&&q.count==1);
    eg_key_exchange(&q,1,2,1,out);
    assert(!out[4]&&!q.count);
    for(i=0;i<EG_KEYS_QUEUE+1;i++)eg_key_push(&q,EG_K4_SHORT);
    eg_key_exchange(&q,2,0,3,out);
    assert(q.count==EG_KEYS_QUEUE&&out[1]==1&&out[0]==3);
    eg_key_exchange(&q,0,0,3,out);
    assert(!q.count&&!out[1]);
    q.id=65535u;
    eg_key_push(&q,EG_K4_LONG);
    eg_key_exchange(&q,1,65535u,1,out);
    assert(!q.id&&!q.count);
    assert(!eg_matrix_step(&m,0,5));
    assert(!eg_matrix_step(&m,30,5));
    assert(eg_matrix_step(&m,40,5)==EG_MATRIX_FIRST+4u);
    assert(!eg_matrix_step(&m,200,5));
    assert(!eg_matrix_step(&m,210,255));
    assert(!eg_matrix_step(&m,250,255));
    assert(!eg_matrix_step(&m,260,6));
    assert(!eg_matrix_step(&m,300,6));
    assert(!eg_matrix_step(&m,310,0));
    assert(!eg_matrix_step(&m,350,0));
    assert(!eg_matrix_step(&m,360,16));
    assert(eg_matrix_step(&m,400,16)==32u);
    puts("PASS: R4.8 queue order, ack/retry, baseline, overflow, wrap, debounce and matrix ambiguity");
    return 0;
}
