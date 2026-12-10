/* Passive PORTB observer: all RB pins remain inputs. */
#include <xc.h>
#include <stdint.h>
#pragma config FOSC=HS, WDTE=OFF, PWRTE=ON, BOREN=OFF
#pragma config LVP=OFF, CPD=OFF, WRT=OFF, CP=OFF
#define _XTAL_FREQ 4000000UL
void main(void) {
 uint8_t frame=0, low;
 INTCON=0; ADCON0=0; ADCON1=6;
 TRISA=0x3Fu; TRISB=0xFFu; TRISC=0xFFu;
 OPTION_REG&=0x7Fu;
 PORTE=1u; TRISE=6u;
 PORTD=0; TRISD=0;
 PORTD=1; __delay_ms(600);
 PORTD=2; __delay_ms(600);
 PORTD=4; __delay_ms(600);
 PORTD=8; __delay_ms(600);
 for (;;) {
  low=(uint8_t)~PORTB;
  PORTD=frame<80u?(uint8_t)(0x10u|(low&15u)):(uint8_t)(0x20u|(low>>4));
  __delay_ms(25);
  if(++frame==160u) frame=0;
 }
}