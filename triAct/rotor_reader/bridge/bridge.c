#include "bridge.h"
#include <inttypes.h>
#include <string.h>

typedef struct { uint16_t raw; uint8_t status; uint64_t at; } sample;
static uint64_t sequence;
static char previous[32][33];
static const char *names[] = {"bottom","top"};

static bool head(const bridge_io *io, char hex[13]) {
    uint8_t b[6];
    if (!io->read(0,0x50,0xfa,b,6)) return false;
    for (int i=0;i<6;i++) snprintf(hex+2*i,3,"%02x",b[i]);
    return strcmp(hex,"000000000000") && strcmp(hex,"ffffffffffff");
}

static const char *capture(const bridge_io *io, sample records[6], char uid[13]) {
    uint64_t start=io->now_us();
    if (!io->begin()) return "fixture-state";
    if (!head(io,uid)) { uid[0]=0; return "head-identity"; }
    for (unsigned pair=0;pair<3;pair++) {
        if (pair) io->wait_us(5000);
        for (unsigned die=0;die<2;die++) {
            uint8_t conf[2], prior, raw[2], after;
            unsigned address=0x40+die;
            if (!io->read(die,address,0x07,conf,2)) return "sensor-io";
            if ((conf[0]&0x20) || (conf[1]&3)) return "sampling-mode";
            if (!io->read(die,address,0x0b,&prior,1) ||
                !io->read(die,address,0x0c,raw,2)) return "sensor-io";
            sample *s=&records[2*pair+die];
            s->at=io->now_us();
            if (!io->read(die,address,0x0b,&after,1)) return "sensor-io";
            if ((prior&0x7f)!=0x27 || (after&0x7f)!=0x27) return "magnet-status";
            s->raw=(uint16_t)(((raw[0]&15u)<<8)|raw[1]);
            s->status=after;
        }
    }
    char end_uid[13];
    if (!head(io,end_uid) || strcmp(uid,end_uid)) return "head-changed";
    if (io->now_us()-start>80000) return "capture-deadline";
    return NULL;
}

void command(const bridge_io *io, const char *line, FILE *out) {
    const char *challenge="";
    const char *error="bad-request";
    char head_uid[13]={0};
    sample records[6];
    if (strlen(line)==36 && !memcmp(line,"RR1 ",4) &&
        strspn(line+4,"0123456789abcdef")==32) {
        challenge=line+4;
        if (sequence==UINT64_MAX) error="sequence-exhausted";
        else {
            error=NULL;
            for (size_t i=0;i<32;i++) if (!strcmp(previous[i],challenge)) error="replayed-challenge";
            if (!error) {
                strcpy(previous[sequence%32],challenge);
                sequence++;
                error=capture(io,records,head_uid);
            }
        }
    }
    fprintf(out,"{\"schema\":\"triact.rotor-raw/1\",\"challenge\":\"%s\",\"reader_uid\":\"%s\","
            "\"boot_id\":\"%s\",\"sequence\":%" PRIu64 ",\"evidence\":\"%s\"",
            challenge,io->uid,io->boot,sequence,io->evidence);
    if (*head_uid) fprintf(out,",\"head_uid\":\"%s\"",head_uid);
    if (error) fprintf(out,",\"error\":{\"code\":\"%s\"}}\n",error);
    else {
        fputs(",\"samples\":[",out);
        for (unsigned i=0;i<6;i++) fprintf(out,"%s{\"die\":\"%s\",\"raw\":%u,\"status\":%u,\"at_us\":%" PRIu64 "}",
            i?",":"",names[i%2],records[i].raw,records[i].status,records[i].at);
        fputs("]}\n",out);
    }
    fflush(out);
}

void run_bridge(const bridge_io *io) {
    char line[40]; size_t used=0; bool bad=false;
    for (;;) {
        int c=getchar();
        if (c==EOF) {
#ifdef PICO_ON_DEVICE
            io->wait_us(1000); continue;
#else
            return;
#endif
        }
        if (c=='\n') {
            if (used && line[used-1]=='\r') used--;
            line[used]=0;
            command(io,bad?"":line,stdout); used=0; bad=false;
        } else if (c<=0 || used>=sizeof(line)-1) bad=true;
        else line[used++]=(char)c;
    }
}
