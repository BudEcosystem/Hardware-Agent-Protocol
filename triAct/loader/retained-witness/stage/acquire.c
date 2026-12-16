#include "policy.h"
#include "hardware/adc.h"
#include "hardware/watchdog.h"
#include "pico/stdlib.h"
#include <stdio.h>
/* Observer-only image until a physical, fitted set of four bands exists. */
static const profile_t profile={.enrolled=false};
static uint16_t analog(unsigned n) {
    adc_select_input(n); (void)adc_read(); return adc_read();
}
static uint16_t mux(unsigned n) {
    gpio_put_masked(7u<<4,n<<4); busy_wait_us_32(12);return analog(0);
}
static void scan(sample_t *s,uint8_t cmd) {
    uint64_t start=time_us_64(); gpio_clr_mask(15);
    busy_wait_us_32(100);s->idle=analog(1);
    for(unsigned j=0;j<4;j++)s->dark[j]=mux(j);
    for(unsigned i=0;i<4;i++) {
        gpio_put(i,1);busy_wait_us_32(100);s->current[i]=analog(1);
        for(unsigned j=0;j<4;j++)s->lit[i][j]=mux(j);
        gpio_put(i,0);busy_wait_us_32(100);
    }
    s->received[0]=mux(4);s->received[1]=mux(5);s->supply=mux(6);
    s->previous=cmd;uint64_t dt=time_us_64()-start;
    s->elapsed_us=dt>65535?65535:(uint16_t)dt;
}
int main(void) {
    stdio_init_all();adc_init();adc_gpio_init(26);adc_gpio_init(27);
    for(unsigned i=0;i<=10;i++){
        gpio_init(i);gpio_put(i,0);gpio_set_dir(i,GPIO_OUT);
        if(i<4)gpio_set_drive_strength(i,GPIO_DRIVE_STRENGTH_12MA);
    }
    watchdog_enable(15,true);proof_t history={0,false};uint8_t cmd=0;uint64_t last=0;
    for(;;) {
        sample_t s;scan(&s,cmd);proof_t now=evaluate(&s,&profile);
        proof_t out=publish(history,now);history=now;
        if(!out.healthy)gpio_put(10,0);
        cmd=out.bits;gpio_put_masked(3u<<7,cmd<<7);
        if(out.healthy){
            gpio_put(10,1);gpio_put(9,1);busy_wait_us_32(1);gpio_put(9,0);
        }
        watchdog_update();
        if(time_us_64()-last>250000) {
            last=time_us_64();printf("SW1 %u %u",s.elapsed_us,s.idle);
            for(unsigned i=0;i<4;i++)printf(" %u,%u,%u",s.dark[i],s.lit[i][i],s.current[i]);
            printf("\n");
        }
    }
}
