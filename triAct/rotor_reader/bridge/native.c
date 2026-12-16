#define _POSIX_C_SOURCE 200809L
#include "bridge.h"
#include <errno.h>
#include <inttypes.h>
#include <stdlib.h>
#include <string.h>
#include <sys/random.h>
#include <time.h>
static const char *path;
static const char *reader_uid="5252314649583031";
static uint8_t identity[6]={0,4,0xa3,0x12,0x34,0x56};
static int raw[2],status[2],delta,mode,fault,reads[2],uids;
static uint64_t modeled_us;
static bool raw_stamp_pending;
static uint64_t wall_us(void) {
    struct timespec t; clock_gettime(CLOCK_MONOTONIC,&t);
    return (uint64_t)t.tv_sec*1000000u+(uint64_t)t.tv_nsec/1000u;
}
static uint64_t now(void) {
    if (!raw_stamp_pending) return wall_us(); /* real start and burst deadline */
    raw_stamp_pending = false;
    return modeled_us;
}
static void wait_us(unsigned us) {
    /* An independent sensor MCU keeps its register timing while the Linux
     * simulation process is descheduled. A raw event cannot precede its
     * physical-time budget; the real host RTT and burst deadline still apply. */
    modeled_us += us;
    struct timespec deadline = {
        (time_t)(modeled_us / 1000000u), (long)(modeled_us % 1000000u) * 1000
    };
    while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &deadline, NULL) == EINTR) {}
}
static bool begin(void) {
    modeled_us = wall_us();
    raw_stamp_pending = false;
    FILE *f=fopen(path,"r"); if (!f) return false;
    char line[200],extra; bool ok=fgets(line,sizeof(line),f)!=NULL; fclose(f);
    mode=fault=delta=uids=reads[0]=reads[1]=0;
    int n=ok?sscanf(line,"%d %d %d %d %d %d %d %c",&raw[0],&raw[1],&status[0],&status[1],&delta,&mode,&fault,&extra):0;
    return n>=4 && n<=7 && raw[0]>=-1 && raw[0]<=4095 && raw[1]>=-1 && raw[1]<=4095 &&
        status[0]>=0 && status[0]<=255 && status[1]>=0 && status[1]<=255 && delta>=-4095 && delta<=4095;
}
static bool reg_read(unsigned bus,unsigned addr,unsigned reg,uint8_t *b,size_t len) {
    if (bus==0 && addr==0x50 && reg==0xfa && len==6) {
        memcpy(b,identity,6); uids++;
        if (fault==1 && uids==2) b[5]++;
        return fault!=2;
    }
    if (bus>=2 || addr!=0x40+bus || raw[bus]<0) return false;
    if (reg==0x07 && len==2) { b[0]=(uint8_t)(mode>>8); b[1]=(uint8_t)mode; return true; }
    if (reg==0x0b && len==1) { *b=(uint8_t)status[bus]; return true; }
    if (reg==0x0c && len==2) {
        unsigned v=(unsigned)(raw[bus]+reads[bus]++*delta)&4095u;
        b[0]=(uint8_t)(v>>8); b[1]=(uint8_t)v;
        wait_us(20); raw_stamp_pending = true; return true;
    }
    return false;
}
int main(int argc,char **argv) {
    for (int i=1;i<argc;i+=2) {
        if (i+1>=argc) return 2;
        const char *v=argv[i+1];
        if (!strcmp(argv[i],"--state")) path=v;
        else if (!strcmp(argv[i],"--reader-uid") && strlen(v)==16 && strspn(v,"0123456789abcdef")==16) reader_uid=v;
        else if (!strcmp(argv[i],"--head-uid") && strlen(v)==12 && strspn(v,"0123456789abcdef")==12) {
            for (int j=0;j<6;j++) { char pair[3]={v[2*j],v[2*j+1],0}; identity[j]=(uint8_t)strtoul(pair,NULL,16); }
        } else return 2;
    }
    if (!path) return 2;
    uint64_t nonce;
    if (getrandom(&nonce,sizeof(nonce),0)!=(ssize_t)sizeof(nonce)) return 1;
    char boot[17]; snprintf(boot,sizeof(boot),"%016" PRIx64,nonce);
    bridge_io io={reader_uid,boot,"fixture",reg_read,now,wait_us,begin};
    run_bridge(&io);
}
