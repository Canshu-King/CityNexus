#ifndef TRIP_WIRE_H
#define TRIP_WIRE_H
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#include <string.h>

#define EG_SYNC 0x31u
#define EG_ACK 0x32u
#define EG_STATUS 0x33u
#define EG_GET_STATUS 0x34u
#define EG_SYNC_LEN 13u
#define EG_ACK_LEN 6u
#define EG_STATUS_LEN 14u
#define EG_MAX_DATA EG_STATUS_LEN
#define EG_MAX_FRAME (EG_MAX_DATA+6u)
#define EG_FLAG_IMPORTANT 1u
#define EG_STATE_TRIP 1u
#define EG_STATE_ALARM 2u
#define EG_STATE_MUTED 4u
#define EG_STATE_IMPORTANT 8u
#define EG_STATE_MASK 15u

static inline uint32_t eg_read32(const uint8_t *p) {
    return (uint32_t)p[0]|(uint32_t)p[1]<<8|(uint32_t)p[2]<<16|(uint32_t)p[3]<<24;
}
static inline void eg_write32(uint8_t *p,uint32_t n) {
    for(unsigned i=0;i<4;i++) p[i]=(uint8_t)(n>>(i*8));
}
static inline uint8_t eg_crc8(const uint8_t *p,unsigned n) {
    uint8_t c=0;
    while(n--) {
        c^=*p++;
        for(unsigned i=0;i<8;i++) c=(uint8_t)((c&0x80u)?((unsigned)c<<1)^7u:((unsigned)c<<1));
    }
    return c;
}
static inline uint8_t eg_encode(uint8_t *f,uint8_t type,uint8_t seq,const uint8_t *p,uint8_t n) {
    if(n>EG_MAX_DATA||(n&&!p))return 0;
    f[0]=0xa5; f[1]=0x5a; f[2]=n; f[3]=type; f[4]=seq;
    if(n)memcpy(f+5,p,n);
    f[5+n]=eg_crc8(f+2,3+n);
    return (uint8_t)(6+n);
}
typedef struct {
    uint8_t buf[EG_MAX_FRAME+1], n;
    bool complete;
} eg_parser_t;
static inline bool eg_feed(eg_parser_t *p,uint8_t value) {
    if(p->complete){p->n=0;p->complete=false;}
    if(p->n>=EG_MAX_FRAME){p->n=0;}
    p->buf[p->n++]=value;
    for(;;) {
        if(!p->n)return false;
        if(p->buf[0]==0xa5 && (p->n==1 || p->buf[1]==0x5a)) {
            if(p->n<3)return false;
            if(p->buf[2]<=EG_MAX_DATA){
                const unsigned need=p->buf[2]+6u;
                if(p->n<need)return false;
                if(p->buf[need-1]==eg_crc8(p->buf+2,need-3u)){
                    p->complete=true;
                    return true;
                }
            }
        }
        memmove(p->buf,p->buf+1,--p->n);
    }
}

/* Basic Gregorian + ISO 8601; no host locale, TZ database or ESP wall-clock assumption. */
static inline int eg_number(const char *s,unsigned n) {
    int out=0;
    while(n--){ if(*s<'0'||*s>'9')return -1;out=out*10+(*s++-'0'); }
    return out;
}
static inline bool eg_leap(int y){return !(y%4)&&((y%100)!=0||!(y%400));}
static inline bool eg_iso_epoch(const char *s,int64_t *epoch) {
    if(!s||strlen(s)<20||strlen(s)>40||s[4]!='-'||s[7]!='-'||
       (s[10]!='T'&&s[10]!=' ')||s[13]!=':'||s[16]!=':')return false;
    int y=eg_number(s,4), m=eg_number(s+5,2), d=eg_number(s+8,2),
        h=eg_number(s+11,2), mi=eg_number(s+14,2), sec=eg_number(s+17,2);
    const int md[12]={31,28,31,30,31,30,31,31,30,31,30,31};
    if(y<1970||y>2100||m<1||m>12||d<1||d>md[m-1]+(m==2&&eg_leap(y))||h<0||h>23||
       mi<0||mi>59||sec<0||sec>59)return false;
    const char *tz=s+19;
    if(*tz=='.'){
        ++tz;
        if(*tz<'0'||*tz>'9')return false;
        while(*tz>='0'&&*tz<='9')++tz;
    }
    int offset=0;
    if(*tz=='Z'&&!tz[1]) {}
    else if((*tz=='+'||*tz=='-')&&strlen(tz)==6&&tz[3]==':') {
        int th=eg_number(tz+1,2),tm=eg_number(tz+4,2);
        if(th<0||th>23||tm<0||tm>59)return false;
        offset=(th*3600+tm*60)*(*tz=='-'?-1:1);
    } else return false;
    int day=d-1;
    for(int a=1970;a<y;a++)day+=365+eg_leap(a);
    for(int a=1;a<m;a++)day+=md[a-1]+(a==2&&eg_leap(y));
    *epoch=(int64_t)day*86400+h*3600+mi*60+sec-offset;
    return true;
}
#endif
