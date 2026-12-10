/* Standalone HJ-5G PIC16F877A keypad probe; NOT EdgeGuide production firmware. */
#include <xc.h>
#include <stdint.h>
#pragma config FOSC=HS, WDTE=OFF, PWRTE=ON, BOREN=OFF
#pragma config LVP=OFF, CPD=OFF, WRT=OFF, CP=OFF
#define _XTAL_FREQ 4000000UL
#define IDLE 0xFFu
#define INVALID 0xFEu

/* No scan before physical arm: first see all keys released, then hold K1
 * alone for 2 s and release. Disconnect PICkit and PS/2 before arming. */
static uint8_t stable_sample(void) {
    uint8_t drive, answer=IDLE;
    if (PORTB!=IDLE) return INVALID;  /* Direct key, stuck input or release fault. */
    for (drive=0;drive<4u;++drive) {
        uint8_t mask=(uint8_t)(0x10u<<drive), pins, sense, bit=0;
        TRISB=IDLE;
        PORTB=0u;                  /* No high output latch. */
        TRISB=(uint8_t)~mask;       /* Exactly one output, low. */
        __delay_us(8);
        pins=PORTB;
        TRISB=IDLE;                /* Release before decoding or returning. */
        if (((uint8_t)~pins&0xF0u)!=mask) return INVALID;
        sense=(uint8_t)~pins&0x0Fu;
        if (sense==0u) continue;
        if (answer!=IDLE || (sense&(sense-1u))) return INVALID;
        while ((sense>>bit)!=1u) ++bit;
        answer=(uint8_t)((drive<<2)|bit);
    }
    return answer;
}

void main(void) {
    uint8_t phase=0, pulse=0, held=0, prev=IDLE, same=0, ready=0;
    INTCON=0; ADCON0=0; ADCON1=6;
    TRISA=0x3Fu; TRISC=IDLE; TRISB=IDLE; PORTB=0;
    OPTION_REG&=0x7Fu;              /* Weak PORTB pull-ups; outputs never high. */
    PORTE=1u; TRISE=6u;             /* Quiet buzzer only; RE1/RE2 remain inputs. */
    PORTD=0; TRISD=0;
    for (;;) {
        uint8_t pins=PORTB;
        if (phase==0u) {
            if (pins==IDLE) { if (++pulse==10u) {phase=1; pulse=0;} }
            else pulse=0;
        } else if (phase==1u) {
            if (pins==0xFEu) { if (++held==200u) { phase=2; pulse=0; } }
            else held=0;
        } else if (phase==2u) {
            if (pins==IDLE) { if (++pulse==10u) {phase=3; PORTD=0x20u; ready=1;} }
            else if (pins==0xFEu) pulse=0;
            else {phase=0; pulse=0; held=0;}
        } else if (phase==3u) {
            uint8_t result=stable_sample();
            if (result==INVALID) { phase=4; PORTD=0x10u; }
            else {
                if (result!=prev) { prev=result; same=1; }
                else if (same<4u) ++same;
                if (same==4u) {
                    if (result==IDLE) { ready=1; PORTD&=0x2Fu; }
                    else if (ready) { PORTD=(uint8_t)(0x30u|result); ready=0; }
                }
            }
        }
        __delay_ms(10);
    }
}
