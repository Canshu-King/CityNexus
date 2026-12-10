#include <assert.h>
#include <stdio.h>
#include "../main/trip_wire.h"
int main(void) {
  uint8_t f[EG_MAX_FRAME], q[EG_SYNC_LEN]={0}, n;
  eg_parser_t parser={0};
  eg_write32(q, 0x01020304); eg_write32(q+4, 600); eg_write32(q+8,1200);q[12]=1;
  n=eg_encode(f, EG_SYNC, 23, q, sizeof(q));
  assert(n==19 && f[5]==4 && eg_read32(f+9)==600);
  for(int i=0;i<19;i++)assert(eg_feed(&parser,f[i])==(i==18));
  assert(parser.buf[3]==EG_SYNC && parser.buf[4]==23);
  f[18]^=0x80;
  for(int i=0;i<19;i++)assert(!eg_feed(&parser,f[i]));
  uint8_t st[EG_STATUS_LEN]={0};
  n=eg_encode(f,EG_STATUS,42,st,sizeof(st));assert(n==20);
  assert(!eg_feed(&parser,0xa5));assert(!eg_feed(&parser,0xa5));
  for(int i=0;i<20;i++) assert(eg_feed(&parser,f[i])==(i==19));
  assert(parser.buf[3]==EG_STATUS && parser.buf[4]==42);
  int64_t a,b;
  assert(eg_iso_epoch("2026-12-10T18:00:00+08:00",&a));
  assert(eg_iso_epoch("2026-12-10T10:00:00.123456Z",&b)&&a==b);
  assert(eg_iso_epoch("2026-12-10T05:00:00-05:00",&b)&&a==b);
  assert(!eg_iso_epoch("2026-12-10T10:00:00",&b));
  assert(!eg_iso_epoch("2026-02-29T10:00:00Z",&b));
  assert(eg_iso_epoch("2028-02-29T10:00:00Z",&b));
  assert(!eg_iso_epoch("2026-12-10T10:00:00+08:99",&b));
  puts("ESP shared C wire: framing, CRC rejection, resynchronization, 32-bit LE, UTC/offset and invalid date PASS");
  return 0;
}
