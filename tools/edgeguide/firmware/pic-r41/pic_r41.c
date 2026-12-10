/* EdgeGuide PIC R4.1. HJ-5G / PIC16F877A, XC8, 4 MHz HS.
 * RE1 TX -> ESP39, RC0 RX <- ESP40, same TXS wiring.
 * RE0 active-low buzzer. JP1 LED ON / JP2 SEG OFF.
 * Board starts at 1200 8N1; no free-running TX; K1 short acknowledges, K1 long emits WAKE; K2 keeps 1200.
 * No EEPROM state: after power loss there is no trustworthy clock, wait for sync.
 */
#include <xc.h>
#include <stdint.h>
#include "journey_model.h"
#include "terminal_keys.h"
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
static eg_wake_button wake,extra_keys[3];
static eg_keys_queue key_events;
#ifdef EDGEGUIDE_MATRIX_RB
static eg_matrix_key matrix_key;
#endif
static void scan_key(void);
static uint8_t idle_seen,error_led,buzz_off=1u;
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
    /* No always-on ready LEDs: active-high L6/RD6 and L7/RD7 stay off. */
    uint8_t b=0u;
    uint8_t next_buzz_off=(uint8_t)!( (f&EG_RISK) && !(f&EG_MUTED) && subsec<120u );
    if(f&EG_HAS_PLAN) b|=0x01u;
    if(f&EG_PROTECTED) b|=0x02u;
    if((f&EG_RISK)&&!(f&EG_MUTED)&&subsec<500u) b|=0x04u;
    if(f&EG_MUTED) b|=0x08u;
    if(error_led) b|=0x10u;
    if(next_buzz_off!=buzz_off){buzz_off=next_buzz_off;PORTE=0x02u|buzz_off;}
    PORTD=(uint8_t)(b&0x3fu);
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
    eg_finish_frame(out,kind,len,seq);
    wait_until((uint16_t)(timer_now()+2000u));
    for(j=0;j<n;j++){
        tx_byte(out[j]);
        if(j+1u<n) wait_until((uint16_t)(timer_now()+1500u));
        tick();scan_key();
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
    } else if(t==EG_KEYS_GET&&n==3u&&input.body[3]<=2u){
        uint8_t caps=EG_KEYS_CAP_BASIC;
#ifdef EDGEGUIDE_MATRIX_RB
        caps|=EG_KEYS_CAP_MATRIX;
#endif
        eg_key_exchange(&key_events,input.body[3],
            (uint16_t)input.body[4]|((uint16_t)input.body[5]<<8),caps,out+5);
        reply(EG_KEYS_STATUS,5u,seq);
    } else if(t==EG_WAKE_GET&&n==0u){
        eg_wake_bytes(&wake,out+5);reply(EG_WAKE_STATUS,2u,seq);
    } else if(t==0x01u&&n==0u){
        reply(0x81u,0u,seq); /* optional D1 compatibility, not a journey ACK */
    }
}
#ifdef EDGEGUIDE_MATRIX_RB
/* Only compile after verifying passive 4x4 contacts between RB4..7 and RB0..3
 * and no other active drivers on those pins. All unselected pins are inputs.
 * A held independent switch suppresses matrix actions. PICkit must be detached.
 */
static uint8_t scan_matrix(uint8_t direct) {
    uint8_t row,col,low,found=0;
    if(direct)return 255u;
    PORTB=0;
    for(row=0;row<4u;row++){
        TRISB=(uint8_t)~(0x10u<<row);
        NOP();NOP();NOP();NOP();NOP();NOP();NOP();NOP();
        low=(uint8_t)(~PORTB)&15u;
        TRISB=0xff;
        for(col=0;col<4u;col++)if(low&(1u<<col)){
            if(found)return 255u;
            found=(uint8_t)(row*4u+col+1u);
        }
    }
    return found;
}
#endif
static void scan_key(void) {
    uint8_t r,press,i;
    if((uint16_t)(ms-key_ms)<10u) return;
    key_ms=ms;
    r=(uint8_t)(~PORTB)&15u;
    press=eg_wake_step(&wake,ms,r&1u);
    if(press==EG_KEY_SHORT){
        if((eg_flags(&plan)&EG_RISK)&&!plan.muted){
            eg_confirm(&plan);eg_key_push(&key_events,EG_ALARM_ACK);
        } else eg_key_push(&key_events,EG_K1_SHORT);
    } else if(press==EG_KEY_LONG)eg_key_push(&key_events,EG_K1_LONG);
    for(i=0;i<3u;i++){
        press=eg_wake_step(&extra_keys[i],ms,(r>>(i+1u))&1u);
        if(i==0u&&press==EG_KEY_LONG)error_led=0;
        if(press==EG_KEY_SHORT)eg_key_push(&key_events,(uint8_t)(3u+i*2u));
        else if(press==EG_KEY_LONG)eg_key_push(&key_events,(uint8_t)(4u+i*2u));
    }
#ifdef EDGEGUIDE_MATRIX_RB
    press=eg_matrix_panel_step(&matrix_key,ms,scan_matrix(r));
    if(press)eg_key_push(&key_events,press);
#endif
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
