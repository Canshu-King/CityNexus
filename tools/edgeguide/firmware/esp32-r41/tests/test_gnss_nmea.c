#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "gnss_nmea.h"

static void frame(char *buf,const char *body){
    unsigned x=0;
    for(const char *p=body;*p;p++)x^=(unsigned char)*p;
    snprintf(buf,120,"$%s*%02X",body,x);
}
int main(void){
    bool valid=false;double lat=0,lon=0;char message[120];
    frame(message,"GNRMC,982323.00,A,3912.3456,N,11707.7339,E,0.0,,101226,,,A");
    assert(eg_rmc(message,&valid,&lat,&lon)&&valid);
    assert(fabs(lat-39.20576)<.00001&&fabs(lon-117.1288983)<.00001);
    message[9]^=1; assert(!eg_rmc(message,&valid,&lat,&lon));
    frame(message,"GPRMC,052323.00,V,,,,,,,101226,,,N");
    assert(eg_rmc(message,&valid,&lat,&lon)&&!valid);
    frame(message,"GPRMC,052323.00,A,9000.0001,S,18000.0000,W,0.0,,101226,,,A");
    assert(eg_rmc(message,&valid,&lat,&lon)&&!valid);
    frame(message,"BDRMC,052323.00,A,3912.3456,S,11707.7339,W,0.0,,101226,,,A");
    assert(eg_rmc(message,&valid,&lat,&lon)&&valid&&lat<0&&lon<0);
    frame(message,"GNRMC,052323.00,A,3961.3456,N,11707.7339,E,0.0,,101226,,,A");
    assert(eg_rmc(message,&valid,&lat,&lon)&&!valid);
    puts("GNSS NMEA tests OK");
}
