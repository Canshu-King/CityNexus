/* EdgeGuide PIC R3. HJ-5G / PIC16F877A, XC8, 4 MHz HS.
 * RE1 TX -> ESP39, RC0 RX <- ESP40, same TXS wiring.
 * RE0 active-low buzzer. JP1 LED ON / JP2 SEG OFF.
 * Board starts at 1200 8N1; no free-running TX; buttons: K1 local acknowledge.
 * No EEPROM state: after power loss there is no trustworthy clock, wait for sync.
 */
#include <xc.h>
#include <stdint.h>
#include "journey_model.h"
#pragma config FOSC=HS
#pragma config WDTE=OFF
#pragma config PWRTE=ON
#pragma config BOREN=OFF
#pragma config LVP=OFF
#pragma config CPD=OFF
#pragma config WRT=OFF
#pragma config CP=OFF
#define BIT_US 833u
#define RX PORTCbits.RC0
static eg_plan plan;
static eg_rx input;
static uint8_t idle_seen,keys_raw,key_ticks,key_stable,error_led,buzz_off=1u;
static uint16_t tick_us,ms,subsec,last_rx_ms,key_ms;
static uint8_t out[EG_MAX_PAYLOAD+6u];

static uint16_t timer_now(void) {
    uint8_t h,l;
    do {h=TMR1H;l=TMR1L;} while(h!=TMR1H);
    return (uint16_t)(((uint16_t)h<<8)|l);
}
static void wait_until(uint16_t t) {
    while((int16_t)(timer_now()-t)<0) { }
}
static void tick(void) {
    uint16_t now=timer_now();
    while((uint16_t)(now-tick_us)>=1000u) {
        tick_us+=1000u;++ms;
        if(++subsec==1000u){subsec=0;eg_tick_second(&plan);}
    }
}
static void outputs(void) {
    uint8_t f=eg_flags(&plan);
    uint8_t b=0x80u;
    uint8_t next_buzz_off=(uint8_t)!( (f&EG_RISK) && !(f&EG_MUTED) && subsec<120u );
    if(f&EG_HAS_PLAN) b|=0x01u;
    if(f&EG_PROTECTED) b|=0x02u;
    if((f&EG_RISK)&&!(f&EG_MUTED)&&subsec<500u) b|=0x04u;
    if(f&EG_MUTED) b|=0x08u;
    if(error_led) b|=0x10u;
    if(next_buzz_off!=buzz_off){buzz_off=next_buzz_off;PORTE=0x02u|buzz_off;}
    PORTD=b;
}
static void tx_byte(uint8_t b) {
    uint8_t i;
    uint16_t t=timer_now();
    PORTE=buzz_off;t+=BIT_US;wait_until(t);
    for(i=0;i<8u;i++){
        PORTE=(b&1u)?(0x02u|buzz_off):buzz_off;
        b>>=1;t+=BIT_US;wait_until(t);
    }
    PORTE=0x02u|buzz_off;t+=BIT_US;wait_until(t);
}
static uint8_t rx_byte(uint16_t start,uint8_t *b) {
    uint8_t i,x=0;
    uint16_t t=(uint16_t)(start+BIT_US/2u);
    wait_until(t);if(RX) return 0;
    for(i=0;i<8u;i++){
        t+=BIT_US;wait_until(t);
        x>>=1;if(RX) x|=0x80u;
    }
    t+=BIT_US;wait_until(t);
    if(!RX) return 0;
    *b=x;return 1;
}
static void reply(uint8_t kind,uint8_t len,uint8_t seq) {
    uint8_t j,n=len+6u;
    out[0]=0xa5u;out[1]=0x5au;out[2]=len;out[3]=kind;out[4]=seq;
    out[5u+len]=eg_crc(out+2,len+3u);
    wait_until((uint16_t)(timer_now()+2000u));
    for(j=0;j<n;j++){
        tx_byte(out[j]);
        if(j+1u<n) wait_until((uint16_t)(timer_now()+1500u));
        tick();
    }
    idle_seen=0;last_rx_ms=ms;
}
static void request(void) {
    uint8_t n=input.body[0],t=input.body[1],seq=input.body[2],ret;
    uint32_t prior;
    if(t==EG_SYNC&&n==13u){
        prior=plan.tag;ret=eg_apply(&plan,input.body+3);
        if(ret==EG_APPLIED&&prior!=plan.tag) subsec=0;
        outputs(); /* local state and outputs are applied before ACK transmission */
        eg_reply_ack(&input,ret,&plan,out+5);
        reply(EG_ACK,6u,seq);
    } else if(t==EG_GET_STATUS&&n==0u){
        eg_status(&plan,out+5);reply(EG_STATUS,14u,seq);
    } else if(t==0x01u&&n==0u){
        reply(0x81u,0u,seq); /* optional D1 compatibility, not a journey ACK */
    }
}
static void scan_key(void) {
    uint8_t r;
    if((uint16_t)(ms-key_ms)<10u) return;
    key_ms=ms;
    r=(uint8_t)(~PORTB)&1u;
    if(r!=keys_raw){keys_raw=r;key_ticks=0;return;}
    if(key_ticks<3u){++key_ticks;return;}
    if(r!=key_stable){
        key_stable=r;
        if(r) eg_confirm(&plan);
    }
}
static void init_board(void) {
    INTCON=0;ADCON0=0;ADCON1=0x06;
    TRISA=0x3f;TRISB=0xff;OPTION_REG&=0x7fu;TRISC=0xff;
    PORTD=0;TRISD=0;
    PORTE=0x03u;TRISE=0x04;
    T1CON=0;TMR1H=0;TMR1L=0;T1CON=0x01;
    tick_us=timer_now();outputs();
}
void main(void) {
    uint8_t b,result;
    uint16_t edge;
    init_board();
    for(;;) {
        if(RX) idle_seen=1;
        else if(idle_seen) {
            edge=timer_now();idle_seen=0;
            if(rx_byte(edge,&b)){
                tick();
                if((uint16_t)(ms-last_rx_ms)>100u) eg_reset_rx(&input);
                last_rx_ms=ms;
                result=eg_receive(&input,b);
                if(result==1u) request();
                else if(result==2u) error_led=1;
            } else {
                error_led=1;eg_reset_rx(&input);tick();last_rx_ms=ms;
            }
        }
        tick();scan_key();outputs();
        if((uint16_t)(ms-last_rx_ms)>100u) eg_reset_rx(&input);
    }
}
