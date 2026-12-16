#include "bridge.h"
#include "hardware/i2c.h"
#include "pico/rand.h"
#include "pico/stdlib.h"
#include "pico/unique_id.h"
#include <ctype.h>
#include <inttypes.h>

static bool reg_read(unsigned bus,unsigned address,unsigned reg,uint8_t *out,size_t length) {
    i2c_inst_t *port=bus?i2c1:i2c0;
    uint8_t pointer=(uint8_t)reg;
    return i2c_write_timeout_us(port,(uint8_t)address,&pointer,1,true,2500)==1 &&
           i2c_read_timeout_us(port,(uint8_t)address,out,length,false,2500)==(int)length;
}
static bool begin(void) { return true; }
static void delay(unsigned us) { sleep_us(us); }
int main(void) {
    stdio_init_all();
    i2c_init(i2c0,100000); i2c_init(i2c1,100000);
    for (unsigned pin = 4; pin <= 7; pin++) {
        gpio_disable_pulls(pin);
        gpio_set_function(pin, GPIO_FUNC_I2C);
    }
    char uid[17],boot[17];
    pico_get_unique_board_id_string(uid,sizeof(uid));
    for (unsigned i=0;i<16;i++) uid[i]=(char)tolower((unsigned char)uid[i]);
    snprintf(boot,sizeof(boot),"%016" PRIx64,get_rand_64());
    bridge_io io={uid,boot,"physical",reg_read,time_us_64,delay,begin};
    run_bridge(&io);
}
