idf_component_register(SRCS "main.c" "display.c" "voice_sensors.c" "legacy_voice.c" "pic_business.c" "board_gnss.c" "gnss_nmea.c" INCLUDE_DIRS "." REQUIRES esp_adc esp_driver_spi esp_driver_gpio esp_driver_uart esp_driver_i2s esp_driver_i2c esp_timer esp_hw_support json mbedtls)

set(EDGEGUIDE_USB_BAUD 115200 CACHE STRING "Runtime CH343 UART0 baud (does not change PIC UART1)")
if(NOT EDGEGUIDE_USB_BAUD MATCHES "^(115200|230400|460800|921600)$")
    message(FATAL_ERROR "Unsupported EdgeGuide USB UART0 baud")
endif()
target_compile_definitions(${COMPONENT_LIB} PRIVATE EDGEGUIDE_USB_BAUD=${EDGEGUIDE_USB_BAUD})
# Opt-in board candidate; the validated baseline never samples the encoder pins.
option(EDGEGUIDE_EC11_PRESS "Enable only the EC11 SW switch on the verified 3.3V board input" OFF)
if(EDGEGUIDE_EC11_PRESS)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE EDGEGUIDE_EC11_PRESS=1)
endif()
