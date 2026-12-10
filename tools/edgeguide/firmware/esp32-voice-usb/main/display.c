/* ST7789 4-wire SPI, RGB565, 240x320 portrait. BL must be confirmed externally. */
#include "peripherals.h"
#include "pins.h"
#include "protocol.h"
#include <stdio.h>
#include <string.h>
#include "driver/spi_master.h"
#include "driver/gpio.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_attr.h"
#define W 240
#define H 320
#define BG 0x0863
#define WHITE 0xffff
#define TEAL 0x36f5
#define MUTED 0x9cf3
#define ORANGE 0xfd20
#define RED 0xf986
static spi_device_handle_t spi;
static bool active;
static DMA_ATTR uint8_t buf[W*12*2];
/* 5x7 bitmap glyphs: rows, MSB on left; original compact UI alphabet. */
static const uint8_t letters[36][7]={
{14,17,17,31,17,17,17},{30,17,17,30,17,17,30},{14,17,16,16,16,17,14},{30,17,17,17,17,17,30},{31,16,16,30,16,16,31},{31,16,16,30,16,16,16},{14,17,16,23,17,17,15},{17,17,17,31,17,17,17},{14,4,4,4,4,4,14},{7,2,2,2,18,18,12},{17,18,20,24,20,18,17},{16,16,16,16,16,16,31},{17,27,21,21,17,17,17},{17,25,21,19,17,17,17},{14,17,17,17,17,17,14},{30,17,17,30,16,16,16},{14,17,17,17,21,18,13},{30,17,17,30,20,18,17},{15,16,16,14,1,1,30},{31,4,4,4,4,4,4},{17,17,17,17,17,17,14},{17,17,17,17,17,10,4},{17,17,17,21,21,27,17},{17,17,10,4,10,17,17},{17,17,10,4,4,4,4},{31,1,2,4,8,16,31},
{14,17,19,21,25,17,14},{4,12,4,4,4,4,14},{14,17,1,2,4,8,31},{30,1,1,14,1,1,30},{2,6,10,18,31,2,2},{31,16,16,30,1,1,30},{14,16,16,30,17,17,14},{31,1,2,4,8,8,8},{14,17,17,14,17,17,14},{14,17,17,15,1,1,14}};
static uint8_t glyph(char c,int row){if(c>='A'&&c<='Z')return letters[c-'A'][row];if(c>='0'&&c<='9')return letters[26+c-'0'][row];if(c=='-')return row==3?14:0;if(c==':')return row==2||row==4?4:0;if(c=='.')return row==6?4:0;if(c=='/')return (uint8_t)(1u<<(row*4/6));return 0;}
static esp_err_t send(bool data,const void *p,size_t n){gpio_set_level(PIN_TFT_DC,data);spi_transaction_t t={.length=n*8,.tx_buffer=p};return spi_device_polling_transmit(spi,&t);}
static esp_err_t command(uint8_t c,const uint8_t *d,size_t n){esp_err_t e=send(false,&c,1);return e==ESP_OK&&n?send(true,d,n):e;}
static esp_err_t window(int x,int y,int w,int h){uint8_t a[]={x>>8,x,(x+w-1)>>8,x+w-1};uint8_t b[]={y>>8,y,(y+h-1)>>8,y+h-1};esp_err_t e=command(0x2a,a,4);if(e==ESP_OK)e=command(0x2b,b,4);if(e==ESP_OK)e=command(0x2c,NULL,0);return e;}
static void rect(int x,int y,int w,int h,uint16_t color){if(x<0||y<0||x+w>W||y+h>H||w<=0||h<=0)return;for(int r=0;r<h;r+=12){int rows=h-r<12?h-r:12;for(int i=0;i<w*rows;i++){buf[i*2]=color>>8;buf[i*2+1]=color;}if(window(x,y+r,w,rows)!=ESP_OK||send(true,buf,w*rows*2)!=ESP_OK){active=false;return;}}}
static void text(int x,int y,const char *s,int scale,uint16_t col){int w=(int)strlen(s)*6*scale,h=7*scale;if(w<=0||x+w>W||y+h>H)return;for(int r=0;r<h;r+=12){int rows=h-r<12?h-r:12;for(int j=0;j<rows;j++)for(int i=0;i<w;i++){int gx=(i/scale)%6;uint8_t mask=glyph(s[i/(6*scale)],(r+j)/scale);uint16_t c=gx<5&&(mask&(16u>>gx))?col:BG;int k=2*(j*w+i);buf[k]=c>>8;buf[k+1]=c;}if(window(x,y+r,w,rows)!=ESP_OK||send(true,buf,w*rows*2)!=ESP_OK){active=false;return;}}}
esp_err_t eg_lcd_start(void){if(active)return ESP_OK;/* if prior transaction failed, reinitialization requires reset */if(spi)return ESP_ERR_INVALID_STATE;gpio_config_t g={.pin_bit_mask=(1ULL<<PIN_TFT_DC)|(1ULL<<PIN_TFT_RST),.mode=GPIO_MODE_OUTPUT};esp_err_t e=gpio_config(&g);if(e!=ESP_OK)return e;gpio_set_level(PIN_TFT_RST,0);vTaskDelay(pdMS_TO_TICKS(30));gpio_set_level(PIN_TFT_RST,1);vTaskDelay(pdMS_TO_TICKS(120));spi_bus_config_t b={.mosi_io_num=PIN_TFT_MOSI,.miso_io_num=-1,.sclk_io_num=PIN_TFT_SCK,.quadwp_io_num=-1,.quadhd_io_num=-1,.max_transfer_sz=sizeof(buf)};e=spi_bus_initialize(SPI2_HOST,&b,SPI_DMA_CH_AUTO);if(e!=ESP_OK)return e;spi_device_interface_config_t d={.clock_speed_hz=10000000,.mode=0,.spics_io_num=PIN_TFT_CS,.queue_size=1};e=spi_bus_add_device(SPI2_HOST,&d,&spi);if(e!=ESP_OK){spi_bus_free(SPI2_HOST);return e;}uint8_t fmt=0x55,mad=0x00;if((e=command(0x01,NULL,0))!=ESP_OK)return e;vTaskDelay(pdMS_TO_TICKS(150));if((e=command(0x11,NULL,0))!=ESP_OK)return e;vTaskDelay(pdMS_TO_TICKS(120));if((e=command(0x3a,&fmt,1))!=ESP_OK||(e=command(0x36,&mad,1))!=ESP_OK||(e=command(0x21,NULL,0))!=ESP_OK||(e=command(0x29,NULL,0))!=ESP_OK)return e;active=true;rect(0,0,W,H,BG);rect(12,12,216,50,TEAL);text(20,27,"EDGEGUIDE",3,WHITE);vTaskDelay(pdMS_TO_TICKS(500));rect(0,0,W,H,BG);text(16,15,"EDGEGUIDE",3,TEAL);return active?ESP_OK:ESP_FAIL;}
esp_err_t eg_trip_display(const char *station,const char *times,const char *summary){
    if(!active)return ESP_ERR_INVALID_STATE;
    rect(12,50,216,246,BG);
    text(16,56,"CITYNEXUS / NEXT",2,TEAL);
    char a[17]={0},b[17]={0};
    size_t n=strlen(station); memcpy(a,station,n>16?16:n);
    if(n>16)memcpy(b,station+16,n-16>16?16:n-16);
    text(16,100,a,2,WHITE); if(b[0])text(16,124,b,2,WHITE);
    text(16,174,times,2,WHITE); text(16,220,summary,2,ORANGE);
    return active?ESP_OK:ESP_FAIL;
}
