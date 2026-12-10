#ifndef EG_PROTOCOL_H
#define EG_PROTOCOL_H
#include <stdint.h>
#ifndef EG_LINK_BAUD
#define EG_LINK_BAUD 4800
#endif
#define EG_MAX_PAYLOAD 8u
#define EG_MAX_FRAME (EG_MAX_PAYLOAD+6u)
#define EG_PING 0x01u
#define EG_HEARTBEAT 0x02u
#define EG_LED 0x20u
#define EG_BEEP 0x21u
#define EG_MODE 0x22u
#define EG_STATUS 0x30u
#define EG_ACK 0x7fu
#define EG_PONG 0x81u
#define EG_REPORT 0x90u
#define EG_NACK 0x7eu
#define EG_NAV 0u
#define EG_PAUSE 1u
#define EG_REPLAN 2u
#define EG_ALERT 3u
static inline uint8_t eg_crc(const uint8_t *p, uint8_t n) {
    uint8_t c=0, i;
    while(n--) { c^=*p++; for(i=0;i<8;i++) c=(uint8_t)((c&0x80u)?((unsigned)c<<1)^7u:((unsigned)c<<1)); }
    return c;
}
/* A5 5A LEN TYPE SEQ DATA[LEN] CRC; CRC covers LEN through DATA. */
static inline uint8_t eg_pack(uint8_t *dst,uint8_t type,uint8_t seq,const uint8_t *p,uint8_t len) {
    uint8_t i;
    if(len>EG_MAX_PAYLOAD || (len && !p)) return 0;
    dst[0]=0xa5; dst[1]=0x5a; dst[2]=len; dst[3]=type; dst[4]=seq;
    for(i=0;i<len;i++) dst[5+i]=p[i];
    dst[5+len]=eg_crc(dst+2,(uint8_t)(len+3));
    return (uint8_t)(len+6);
}
static inline uint8_t eg_valid(const uint8_t *p,uint8_t n) {
    return n>=6 && p[0]==0xa5 && p[1]==0x5a && p[2]<=EG_MAX_PAYLOAD &&
        n==(uint8_t)(p[2]+6) && p[n-1]==eg_crc(p+2,(uint8_t)(p[2]+3));
}
#endif
