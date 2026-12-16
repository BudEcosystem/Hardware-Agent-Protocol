#include "policy.h"
#include <stdlib.h>
/* Calibrated transition values at the actual physical knife edge. Four
 * intermediate-gray returns alone do not establish an endpoint. */
static const unsigned eol[] = {4700,8200,14700,27400};
proof_t evaluate(const sample_t *s,const profile_t *p) {
    const proof_t bad={0,false};
    if(!p->enrolled || !s->elapsed_us || s->elapsed_us>4500 ||
       s->idle>24 || s->supply<1800 || s->supply>2300 || s->previous>2)
        return bad;
    for(unsigned i=0;i<2;i++) {
        unsigned ratio=100u*s->received[i];
        if(s->previous & (1u<<i)) {
            if(ratio<82u*s->supply || ratio>110u*s->supply)return bad;
        } else if(ratio>15u*s->supply)return bad;
    }
    bool edge[4],black[4],white[4];
    for(unsigned i=0;i<4;i++) {
        const contrast_t *q=&p->ch[i];
        unsigned base=4095u*eol[i]/(10000u+eol[i]);
        if(q->black_max<20 || q->edge_lo<=q->black_max+50 ||
           q->edge_hi<q->edge_lo || q->white_min<=q->edge_hi+50 ||
           q->white_min>base-155 ||
           abs((int)s->dark[i]-(int)base)>55 ||
           s->current[i]<265 || s->current[i]>625)return bad;
        for(unsigned j=0;j<4;j++) {
            int dx=(int)s->dark[j]-(int)s->lit[i][j];
            if(s->lit[i][j]>4095 || (i!=j && abs(dx)>40))return bad;
            if(i==j) {
                if(dx < -40 || s->lit[i][j]<100)return bad;
                black[i]=dx<=q->black_max;
                edge[i]=dx>=q->edge_lo && dx<=q->edge_hi;
                white[i]=dx>=q->white_min;
            }
        }
    }
    bool c=edge[CAM_CLOSED] && white[CAM_OPEN] &&
           edge[SHOE_CLOSED] && black[SHOE_OPEN];
    bool o=black[CAM_CLOSED] && edge[CAM_OPEN] &&
           white[SHOE_CLOSED] && edge[SHOE_OPEN];
    return (proof_t){(uint8_t)((c?CLIP_CLOSED:0)|(o?CLIP_OPEN:0)),true};
}
proof_t publish(proof_t a,proof_t b) {
    return (proof_t){(uint8_t)(a.healthy&&b.healthy?(a.bits&b.bits):0),a.healthy&&b.healthy};
}
