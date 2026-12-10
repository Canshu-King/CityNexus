
#ifndef EG_TEST_STUBS
#define EG_TEST_STUBS
#include <stdint.h>
#include <stdbool.h>
#include <stdlib.h>
#include <stddef.h>
typedef int esp_err_t;
typedef struct {uint64_t pin_bit_mask;int mode,pull_down_en;} gpio_config_t;
typedef struct {int baud_rate,data_bits,parity,stop_bits,flow_ctrl,source_clk;} uart_config_t;
enum {
    GPIO_NUM_38=38,GPIO_NUM_39=39,GPIO_NUM_40=40,GPIO_MODE_OUTPUT=1, GPIO_PULLDOWN_ENABLE=1,
    UART_NUM_1=1,UART_NUM_0=0, UART_DATA_8_BITS=8, UART_STOP_BITS_1=1,UART_PARITY_DISABLE=0,
    UART_HW_FLOWCTRL_DISABLE=0,UART_SCLK_DEFAULT=0,UART_PIN_NO_CHANGE=-1,ESP_OK=0
};
#define ESP_ERROR_CHECK(x) ((void)(x))
#define pdMS_TO_TICKS(x) (x)
extern int64_t fake_ms;
extern uint8_t tx_buffer[256];
extern unsigned tx_len;
static inline int64_t esp_timer_get_time(void){return fake_ms*1000;}
static inline uint32_t esp_random(void){return 1;}
static inline void esp_rom_delay_us(int n){(void)n;}
static inline int gpio_set_level(int a,int b){(void)a;(void)b;return 0;}
static inline int gpio_config(const gpio_config_t *c){(void)c;return 0;}
static inline int uart_set_baudrate(int a,int b){(void)a;(void)b;return 0;}
static inline int uart_param_config(int u,const uart_config_t *c){(void)u;(void)c;return 0;}
static inline int uart_set_pin(int u,int a,int b,int c,int d){(void)u;(void)a;(void)b;(void)c;(void)d;return 0;}
static inline int uart_driver_install(int u,int a,int b,int c,void *d,int e){(void)u;(void)a;(void)b;(void)c;(void)d;(void)e;return 0;}
static inline bool uart_is_driver_installed(int u){(void)u;return true;}
static inline int uart_flush_input(int u){(void)u;return 0;}
static inline int uart_read_bytes(int u,void *b,size_t n,int t){(void)u;(void)b;(void)n;(void)t;return 0;}
static inline int uart_write_bytes(int u,const void *b,size_t n){(void)u;for(size_t i=0;i<n;i++)tx_buffer[tx_len++]=((const uint8_t*)b)[i];return (int)n;}
static inline int uart_wait_tx_done(int u,int t){(void)u;(void)t;return 0;}
static inline const char *esp_err_to_name(int e){(void)e;return "";}
static inline void vTaskDelay(int n){(void)n;}
#endif
