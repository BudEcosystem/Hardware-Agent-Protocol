#include "pod.h"
#include "clutch.h"
#include <assert.h>
#include <limits.h>
#include <stdio.h>

typedef struct {
    pod_state p;
    pod_inputs in;
    uint32_t t;
    int physical, spindle, play_width, starting_flank;
    bool inverted_encoder;
    unsigned edges, preloads, index, engagements;
    bool bridge;
} rig;
static void init(rig *r, uint32_t now) {
    *r = (rig){.in = {.vm_mv = 12000, .driver_fault = true}, .t = now};
    pod_init(&r->p, 11);
}
static enum pod_status cmd(rig *r, unsigned op, int a, int b, int c) {
    pod_request x = {(uint8_t)op, r->p.boot, r->p.owner, r->p.sequence + 1u, a, b, c};
    return pod_command(&r->p, &x, r->t, r->in);
}
static void step(rig *r, unsigned ticks, bool follow) {
    while (ticks--) {
        enum pod_pulse pulse = pod_tick(&r->p, ++r->t, r->in);
        if (!r->p.permit) r->index = 0;
        if (pulse == POD_PRELOAD_PULSE) {
            assert(!r->p.bridge_enabled && r->p.permit);
            ++r->preloads;
            r->index = (r->index + 1u) % 32u;
        }
        if (r->p.bridge_enabled && !r->bridge) {
            ++r->engagements;
            assert(r->index == (unsigned)((r->physical % 32 + 32) % 32));
        }
        if (pulse == POD_DRIVE_PULSE) {
            assert(r->p.bridge_enabled && r->p.permit);
            r->index = (r->index + (r->p.positive ? 1u : 31u)) % 32u;
            ++r->edges;
            if (follow)
                r->physical += r->p.positive ? 1 : -1;
        }
        r->bridge = r->p.bridge_enabled;
        int min_spindle = r->physical - (r->play_width - r->starting_flank);
        int max_spindle = r->physical + r->starting_flank;
        if (r->spindle < min_spindle) r->spindle = min_spindle;
        if (r->spindle > max_spindle) r->spindle = max_spindle;
        r->in.encoder = r->spindle * (r->inverted_encoder ? -17 : 17) / 75;
        r->in.driver_fault = !r->p.bridge_enabled;
    }
}
static void register_axis(rig *r) {
    assert(cmd(r, POD_CLAIM, 1500, 0, 0) == POD_OK);
    assert(cmd(r, POD_MOVE, 1, 2, 0) == POD_NO_REFERENCE);
    assert(cmd(r, POD_PHASE_REFERENCE, -120, 150, +1) == POD_OK);
}
static void nominal(uint32_t initial) {
    rig r;
    init(&r, initial);
    register_axis(&r);
    assert(cmd(&r, POD_MOVE, 151, 2, 0) == POD_RANGE);
    assert(cmd(&r, POD_MOVE, 75, 2, 0) == POD_OK);
    pod_request old = r.p.last;
    assert(pod_command(&r.p, &old, r.t, r.in) == POD_DUPLICATE);
    old.a = 74;
    assert(pod_command(&r.p, &old, r.t, r.in) == POD_SEQUENCE);
    old.a = 75;
    step(&r, 29, true);
    assert(r.edges == 0 && r.p.permit);
    step(&r, 185, true);
    assert(r.p.mode == POD_HOLD && r.edges == 75 && r.in.encoder == 17);
    assert(cmd(&r, POD_RENEW, 1000, 0, 0) == POD_OK);
    assert(pod_command(&r.p, &old, r.t, r.in) == POD_SEQUENCE);
    assert(cmd(&r, POD_MOVE, -75, 2, 0) == POD_OK);
    step(&r, 210, true);
    assert(r.p.mode == POD_HOLD && r.edges == 150 && r.in.encoder == 0 && r.p.position == 0);
    assert(cmd(&r, POD_STOP, 0, 0, 0) == POD_OK && !r.p.permit);
    assert(cmd(&r, POD_MOVE, 1, 2, 0) == POD_NO_REFERENCE);
    assert(cmd(&r, POD_CLAIM, 1500, 0, 0) == POD_OK);
    assert(pod_command(&r.p, &old, r.t, r.in) == POD_OLD_OWNER);
    pod_init(&r.p, 12);
    assert(pod_command(&r.p, &old, r.t, r.in) == POD_OLD_BOOT);
}
static void normal_release(void) {
    rig r;
    init(&r, 0);
    register_axis(&r);
    assert(cmd(&r, POD_RELEASE, 0, 0, 0) == POD_BUSY);
    assert(cmd(&r, POD_MOVE, 75, 2, 0) == POD_OK);
    step(&r, 40, true);
    assert(cmd(&r, POD_RELEASE, 0, 0, 0) == POD_BUSY && r.p.permit);
    step(&r, 200, true);
    assert(r.p.mode == POD_HOLD && r.edges == 75 && r.in.encoder == 17);
    assert(cmd(&r, POD_RELEASE, 1, 0, 0) == POD_BAD_ARGS && r.p.permit);
    pod_request release = {POD_RELEASE, r.p.boot, r.p.owner, r.p.sequence + 1u, 0, 0, 0};
    pod_request stale = release;
    --stale.owner;
    assert(pod_command(&r.p, &stale, r.t, r.in) == POD_OLD_OWNER && r.p.permit);
    stale = release;
    ++stale.sequence;
    assert(pod_command(&r.p, &stale, r.t, r.in) == POD_SEQUENCE && r.p.permit);
    assert(pod_command(&r.p, &release, r.t, r.in) == POD_OK);
    assert(!r.p.permit && r.p.mode == POD_IDLE);
    r.in.vm_mv = 0;
    step(&r, 2000, true);
    assert(r.p.fault == POD_HEALTHY && r.p.position == 75 && r.in.encoder == 17 && r.edges == 75);
    assert(pod_command(&r.p, &release, r.t, r.in) == POD_DUPLICATE);
}
static void faults(void) {
    rig r;
    init(&r, 0);
    register_axis(&r);
    assert(cmd(&r, POD_MOVE, 75, 2, 0) == POD_OK);
    step(&r, 80, false);
    assert(r.p.fault == POD_FOLLOWING && !r.p.permit && r.edges < 75);
    unsigned count = r.edges;
    step(&r, 500, true);
    assert(r.edges == count);
    assert(cmd(&r, POD_STOP, 0, 0, 0) == POD_OK && r.p.mode == POD_TRIPPED);
    assert(cmd(&r, POD_CLEAR, 0, 0, 0) == POD_OK && r.p.mode == POD_IDLE);
    register_axis(&r);
    r.in.encoder += 1;
    assert(!pod_tick(&r.p, r.t, r.in) && r.p.fault == POD_MANUAL);
    init(&r, 0);
    register_axis(&r);
    assert(cmd(&r, POD_MOVE, 75, 2, 0) == POD_OK);
    step(&r, 38, true);
    count = r.edges;
    r.in.vm_mv = 7800;
    assert(!pod_tick(&r.p, ++r.t, r.in) && r.p.fault == POD_RAIL && !r.p.permit);
    assert(cmd(&r, POD_CLEAR, 0, 0, 0) == POD_TRIP);
    r.in.vm_mv = 12000;
    step(&r, 15, true);
    assert(r.edges == count);
    init(&r, 0);
    register_axis(&r);
    assert(cmd(&r, POD_RENEW, 50, 0, 0) == POD_OK);
    assert(cmd(&r, POD_MOVE, 75, 2, 0) == POD_OK);
    step(&r, 100, true);
    assert(r.p.fault == POD_LEASE && r.edges == 9 && !r.p.permit);
    init(&r, 0);
    register_axis(&r);
    assert(cmd(&r, POD_MOVE, 75, 2, 0) == POD_OK);
    step(&r, 31, true);
    r.in.driver_fault = true;
    assert(!pod_tick(&r.p, ++r.t, r.in) && r.p.fault == POD_DRIVER && !r.edges);
    init(&r, 0);
    register_axis(&r);
    ++r.in.invalid_edges;
    assert(!pod_tick(&r.p, r.t, r.in) && r.p.fault == POD_ENCODER);
    init(&r, 0);
    register_axis(&r);
    assert(cmd(&r, POD_MOVE, 75, 2, 0) == POD_OK);
    r.in.driver_fault = false;
    assert(!pod_tick(&r.p, r.t + 200, r.in) && r.p.fault == POD_CLOCK);
    init(&r, 0);
    pod_init(&r.p, 0);
    assert(cmd(&r, POD_CLAIM, 1500, 0, 0) == POD_TRIP);
    assert(cmd(&r, POD_CLEAR, 0, 0, 0) == POD_TRIP);
}
static void power_cycles(void) {
    rig r;
    init(&r, UINT32_MAX - 100u);
    for (unsigned i = 0; i < 96; ++i) {
        unsigned phase = (unsigned)((r.physical % 32 + 32) % 32);
        unsigned before = r.preloads;
        assert(cmd(&r, POD_CLAIM, 1500, 0, 0) == POD_OK);
        if (i) assert(cmd(&r, POD_PHASE_REFERENCE, -150, 150, 1+(int)((phase+1u)%32u)) == POD_NO_REFERENCE);
        assert(cmd(&r, POD_PHASE_REFERENCE, -150, 150, 1+(int)phase) == POD_OK);
        int distance = i < 32 ? 1 : i < 64 ? -1 : 75;
        assert(cmd(&r, POD_MOVE, distance, 2, 0) == POD_OK);
        step(&r, 250, true);
        assert(r.p.mode == POD_HOLD && r.preloads == before + phase);
        assert(cmd(&r, POD_RELEASE, 0, 0, 0) == POD_OK);
        step(&r, 3, true);
        assert(!r.bridge && r.index == 0);
    }
    /* Manual movement while idle invalidates even a later return to the same count. */
    int remembered = r.in.encoder;
    ++r.in.encoder;
    assert(pod_tick(&r.p, ++r.t, r.in) == POD_NO_PULSE && !r.p.phase_known);
    r.in.encoder = remembered;
    assert(cmd(&r, POD_CLAIM, 1500, 0, 0) == POD_OK);
    assert(cmd(&r, POD_REFERENCE, -150, 150, 1) == POD_NO_REFERENCE);
    assert(cmd(&r, POD_PHASE_REFERENCE, -150, 150, 18) == POD_OK && r.p.phase_index == 17);
    assert(r.engagements == 96);
    init(&r, 0);
    register_axis(&r);
    assert(cmd(&r, POD_MOVE, 75, 2, 0) == POD_OK);
    step(&r, POD_WAKE_MS - 1u, true);
    r.in.driver_fault = false;
    assert(pod_tick(&r.p, ++r.t, r.in) == POD_NO_PULSE && r.p.fault == POD_DRIVER);
    assert(!r.p.bridge_enabled && !r.edges);
    init(&r, 0);
    pod_trip(&r.p, POD_HARDWARE);
    assert(cmd(&r, POD_CLEAR, 0, 0, 0) == POD_TRIP);
    assert(cmd(&r, POD_CLAIM, 1500, 0, 0) == POD_TRIP);
}
/* Project each independent rotor sample onto its allowed spindle interval.
 * Exercise all commissioning flanks, both encoder polarities and the firmware
 * width limit, with a new rail grant and a new relative datum for every move. */
static void backlash_reversals(void) {
    const int widths[] = {1, 13, 17, 64};
    const int moves[] = {90, -171, 5, 6, 2, 54, -24, 70, -73, 18};
    for (unsigned w = 0; w < sizeof widths / sizeof widths[0]; ++w) {
        for (int j = 0; j < 3; ++j) {
            for (int sign = -1; sign <= 1; sign += 2) {
                rig r;
                init(&r, 0);
                r.play_width = widths[w];
                r.starting_flank = j * r.play_width / 2;
                r.inverted_encoder = sign < 0;
                for (unsigned m = 0; m < sizeof moves / sizeof moves[0]; ++m) {
                    assert(cmd(&r, POD_CLAIM, 1500, 0, 0) == POD_OK);
                    int previous = r.spindle;
                    int phase = (r.physical % 32 + 32) % 32;
                    int flank = r.physical - r.spindle + r.starting_flank;
                    int code = phase + 32 * (flank + 65 * r.play_width);
                    if (!m) {
                        assert(cmd(&r, POD_PHASE_REFERENCE, -500, 500, INT32_MIN) == POD_BAD_ARGS);
                        assert(cmd(&r, POD_PHASE_REFERENCE, -500, 500, INT32_MAX) == POD_BAD_ARGS);
                        assert(cmd(&r, POD_PHASE_REFERENCE, -500, 500, 33) == POD_BAD_ARGS);
                        assert(cmd(&r, POD_PHASE_REFERENCE, -500, 500,
                                   sign * (1 + code + (int)POD_REF_RETAINED)) == POD_NO_REFERENCE);
                    } else {
                        code |= (int)POD_REF_RETAINED;
                    }
                    assert(cmd(&r, POD_PHASE_REFERENCE, -500, 500, sign * (1 + code)) == POD_OK);
                    assert(cmd(&r, POD_MOVE, moves[m], 2, 0) == POD_OK);
                    step(&r, 450, true);
                    assert(r.p.mode == POD_HOLD && !r.p.fault && r.p.position == moves[m]);
                    assert(r.p.modeled_spindle == r.spindle - previous);
                    assert(r.p.play_flank == r.physical - r.spindle + r.starting_flank);
                    assert(cmd(&r, POD_RELEASE, 0, 0, 0) == POD_OK);
                    r.in.vm_mv = 0;
                    step(&r, 1, true);
                    r.in.vm_mv = 12000;
                }
            }
        }
    }
}
static void optical_departure_latency(void) {
    unsigned worst_interval=0,worst_extra=0;
    for(unsigned unsafe=0;unsafe<=2;unsafe+=2) { /* dark transition or release aperture */
        for(unsigned offset=0;offset<6;++offset) { /* three challenge slots × two pulse phases */
            rig r; init(&r,0);
            clutch_scan scan={.result=POD_CL_INVALID};
            for(unsigned t=0;t<3;++t)
                r.in.clutch=clutch_sample(&scan,1,scan.slot==1?1u:0u);
            r.p.clutch_monitored=true;
            assert(cmd(&r,POD_CLAIM,1000,-1,0)==POD_OK);
            assert(cmd(&r,POD_PHASE_REFERENCE,-100,200,1)==POD_OK);
            assert(cmd(&r,POD_MOVE,180,2,0)==POD_OK);
            for(unsigned t=0;t<60+offset;++t) {
                r.in.clutch=clutch_sample(&scan,1,scan.slot==1?1u:0u);
                step(&r,1,true);
            }
            assert(r.p.mode==POD_MOVING && r.edges>0);
            unsigned before=r.edges,ms=0;
            while(r.p.mode!=POD_TRIPPED && ms<5) {
                r.in.clutch=clutch_sample(&scan,1,scan.slot==2?unsafe:0u);
                ++ms;
                step(&r,1,true);
            }
            assert(r.p.fault==POD_MANUAL && !r.p.permit && !r.p.bridge_enabled);
            if(ms>worst_interval) worst_interval=ms;
            if(r.edges-before>worst_extra) worst_extra=r.edges-before;
            unsigned stopped=r.edges;step(&r,10,true);assert(r.edges==stopped);
        }
    }
    assert(worst_interval==3 && worst_extra==1);
    printf("Clutch fixture, 12 launch/optical phase cases: detection by %u ms, at most %u further STEP request before veto.\n",worst_interval,worst_extra);
}

static void guarded_takeover(void) {
    /* Stimulus is normalized light returned after driving each emitter; darkness,
     * missing/opaque target, independent open/short, and missed slots fail closed. */
    for (unsigned code=0;code<64;++code) {
        clutch_scan sensor={.result=POD_CL_INVALID};
        unsigned dark=code&3u, eng=(code>>2)&3u, rel=(code>>4)&3u;
        clutch_sample(&sensor,1,dark);
        clutch_sample(&sensor,1,eng);
        enum pod_clutch actual=clutch_sample(&sensor,1,rel);
        enum pod_clutch expected=POD_CL_INVALID;
        if (!dark && eng<=1 && (rel==0 || rel==2) && !(eng && rel))
            expected=eng?POD_CL_ENGAGED:rel?POD_CL_RELEASED:POD_CL_TRANSITION;
        assert(actual==expected);
        assert(clutch_sample(&sensor,3,0)==POD_CL_INVALID);
    }
    rig r; init(&r,0);
    r.p.clutch_monitored=true; r.in.clutch=POD_CL_ENGAGED;
    assert(cmd(&r,POD_CLAIM,1000,0,0)==POD_NO_REFERENCE);
    assert(cmd(&r,POD_CLAIM,1000,-1,1)==POD_NO_REFERENCE);
    assert(cmd(&r,POD_CLAIM,1000,-1,0)==POD_OK);
    r.in.clutch=POD_CL_TRANSITION;
    assert(cmd(&r,POD_PHASE_REFERENCE,-50,50,1)==POD_TRIP);
    assert(!r.p.permit && !r.p.bridge_enabled && r.p.clutch_epoch==1);
    assert(cmd(&r,POD_CLEAR,0,0,0)==POD_TRIP);
    r.in.clutch=POD_CL_ENGAGED;
    assert(cmd(&r,POD_CLEAR,0,0,0)==POD_OK);
    assert(cmd(&r,POD_CLAIM,1000,-1,0)==POD_NO_REFERENCE);
    /* A fresh independently witnessed epoch may be commissioned after deliberate service.
     * The electrical phase and shaft measurement remain the commissioner's responsibility. */
    assert(cmd(&r,POD_CLAIM,1000,-2,0)==POD_OK);
    assert(cmd(&r,POD_PHASE_REFERENCE,-50,50,1)==POD_OK);
    assert(cmd(&r,POD_MOVE,20,4,0)==POD_OK);
    r.in.clutch=POD_CL_INVALID;
    step(&r,35,true);
    assert(!r.edges && !r.p.permit && !r.p.phase_known && r.p.clutch_epoch==2);
    r.in.clutch=POD_CL_ENGAGED;
    assert(cmd(&r,POD_CLEAR,0,0,0)==POD_OK);
    r.in.encoder_activity+=2; /* Net-zero fast hand motion between 1ms observations. */
    step(&r,1,true);
    assert(r.p.clutch_epoch==3 && r.in.encoder==0);
    pod_trip(&r.p,POD_MANUAL);
    r.p.clutch_epoch=INT32_MAX-1u; ++r.in.encoder_activity;
    step(&r,1,true);
    assert(r.p.fault==POD_STORAGE && r.p.clutch_epoch==INT32_MAX);
    assert(cmd(&r,POD_CLEAR,0,0,0)==POD_TRIP);
    init(&r,0); r.p.clutch_monitored=true;
    pod_trip(&r.p,POD_HARDWARE);
    r.in.clutch=POD_CL_ENGAGED;
    step(&r,1,true);
    assert(r.p.clutch_state==POD_CL_INVALID && !r.p.permit);
}

static void prepare_probe(rig *r, int width, int phase, int start, int sign) {
    init(r, 0);
    r->p.clutch_monitored = true;
    r->in.clutch = POD_CL_ENGAGED;
    r->physical = r->spindle = phase;
    r->inverted_encoder = sign < 0;
    r->play_width = width;
    r->starting_flank = start;
    r->in.encoder = phase * sign * 17 / 75;
    assert(cmd(r, POD_CLAIM, 1500, -1, r->in.encoder) == POD_OK);
}
static void probe_recovery(void) {
    const int widths[] = {0, 1, 6, 13, 64};
    unsigned windows = 0;
    for (unsigned w = 0; w < sizeof widths / sizeof widths[0]; ++w) {
        int width = widths[w];
        for (int flank = 0; flank <= width; ++flank) {
            for (int sign = -1; sign <= 1; sign += 2) {
                for (int n = -8; n <= 8; ++n) {
                    if (!n) continue;
                    rig r;
                    int phase = (flank + 13) % 32;
                    prepare_probe(&r, width, phase, flank, sign);
                    int origin = r.spindle;
                    int code = sign * (1 + phase + 32 * width);
                    assert(cmd(&r, POD_PROBE_REFERENCE, n, 2, code) == POD_OK);
                    pod_request same = r.p.last;
                    assert(pod_command(&r.p, &same, r.t, r.in) == POD_DUPLICATE);
                    same.a = -same.a;
                    assert(pod_command(&r.p, &same, r.t, r.in) == POD_SEQUENCE);
                    for (int t = 0; t < 120; ++t) {
                        step(&r, 1, true);
                        assert(r.spindle-origin >= r.p.probe_lower && r.spindle-origin <= r.p.probe_upper);
                    }
                    assert(r.p.mode == POD_HOLD && r.edges == (unsigned)(n > 0 ? n : -n));
                    assert(r.p.phase_index == (unsigned)((phase+n+32)%32) && r.preloads == (unsigned)phase);
                    assert(!r.p.phase_known && r.p.play_flank == UINT8_MAX);
                    assert(cmd(&r, POD_MOVE, 1, 2, 0) == POD_NO_REFERENCE);
                    assert(cmd(&r, POD_PROBE_REFERENCE, -n, 2, code) == POD_BUSY);
                    assert(cmd(&r, POD_PHASE_REFERENCE, -10, 10, code) == POD_BUSY);
                    assert(cmd(&r, POD_RELEASE, 0, 0, 0) == POD_OK && !r.p.permit && !r.p.bridge_enabled);
                    assert(!r.p.phase_known && r.p.play_flank == UINT8_MAX);
                    assert(cmd(&r, POD_CLAIM, 1500, -1, r.in.encoder) == POD_OK);
                    assert(cmd(&r,POD_PHASE_REFERENCE,-20,20,(int)POD_REF_RETAINED+1) == POD_NO_REFERENCE);
                    assert(cmd(&r,POD_MOVE,1,2,0) == POD_NO_REFERENCE);
                    assert(cmd(&r,POD_PROBE_REFERENCE,n,2,code) == POD_BUSY);
                    /* A software release/claim is not a new carrier energy window. */
                    assert(cmd(&r,POD_STOP,0,0,0)==POD_OK);
                    r.in.vm_mv=999; step(&r,1,true); r.in.vm_mv=12000;
                    assert(cmd(&r,POD_CLAIM,1500,-1,r.in.encoder)==POD_OK);
                    int after = (r.physical % 32 + 32) % 32;
                    assert(cmd(&r,POD_PROBE_REFERENCE,-n,2,sign*(1+after+32*width))==POD_OK);
                    assert(cmd(&r,POD_STOP,0,0,0)==POD_OK && !r.p.permit && !r.p.phase_known);
                    ++windows;
                }
            }
        }
    }
    rig r;
    init(&r,0);register_axis(&r);
    assert(cmd(&r,POD_PROBE_REFERENCE,1,2,1)==POD_NO_REFERENCE);
    prepare_probe(&r,13,0,0,1);
    assert(cmd(&r,POD_PROBE_REFERENCE,9,2,1)==POD_BAD_ARGS);
    assert(cmd(&r,POD_PROBE_REFERENCE,-9,2,1)==POD_BAD_ARGS);
    assert(cmd(&r,POD_PROBE_REFERENCE,8,2,1+32*65)==POD_BAD_ARGS);
    assert(cmd(&r,POD_PROBE_REFERENCE,8,2,INT32_MIN)==POD_BAD_ARGS);
    r.in.vm_mv=0;
    assert(cmd(&r,POD_PROBE_REFERENCE,8,2,1)==POD_TRIP && !r.p.permit);
    prepare_probe(&r,13,0,0,1);
    assert(cmd(&r,POD_PROBE_REFERENCE,8,2,1+32*13)==POD_OK);
    step(&r,37,true);
    r.in.encoder=-1;
    assert(!pod_tick(&r.p,++r.t,r.in) && r.p.fault==POD_FOLLOWING && !r.p.permit);
    prepare_probe(&r,0,0,0,1);
    assert(cmd(&r,POD_PROBE_REFERENCE,8,2,1)==POD_OK);
    step(&r,120,false);
    assert(r.p.fault==POD_FOLLOWING && r.edges==8 && !r.p.permit);
    prepare_probe(&r,13,0,0,1);
    assert(cmd(&r,POD_PROBE_REFERENCE,8,2,1+32*13)==POD_OK);
    step(&r,37,true);
    assert(cmd(&r,POD_STOP,0,0,0)==POD_OK && !r.p.permit && !r.p.phase_known);
    unsigned count=r.edges;
    step(&r,300,true);
    assert(r.edges==count && cmd(&r,POD_MOVE,1,2,0)==POD_NO_REFERENCE);
    printf("Unknown contact: %u independent bounded windows, both signs, all starting flanks, widths 0/1/6/13/64, ±1..8 pulses; wrong-way and zero-play stall veto.\n",windows);
}
static void recover_manual_only(void) {
    rig r;
    prepare_probe(&r,13,0,0,1);
    assert(cmd(&r,POD_PROBE_REFERENCE,8,2,1+32*13)==POD_OK);
    step(&r,36,true);
    r.in.clutch=POD_CL_RELEASED; step(&r,1,true);
    assert(r.p.fault==POD_MANUAL && !r.p.permit && !r.p.phase_known);
    assert(cmd(&r,POD_RECOVER_MANUAL,0,-2,r.in.encoder)==POD_TRIP);
    r.in.clutch=POD_CL_ENGAGED;
    assert(cmd(&r,POD_RECOVER_MANUAL,0,-1,r.in.encoder)==POD_TRIP);
    assert(cmd(&r,POD_RECOVER_MANUAL,0,-2,r.in.encoder+1)==POD_TRIP);
    assert(cmd(&r,POD_RECOVER_MANUAL,1,-2,r.in.encoder)==POD_TRIP);
    r.in.vm_mv=0;
    assert(cmd(&r,POD_RECOVER_MANUAL,0,-2,r.in.encoder)==POD_TRIP);
    r.in.vm_mv=12000;
    pod_request req={POD_RECOVER_MANUAL,r.p.boot-1,r.p.owner,r.p.sequence+1,0,-2,r.in.encoder};
    assert(pod_command(&r.p,&req,r.t,r.in)==POD_OLD_BOOT);
    req.boot=r.p.boot;--req.owner;
    assert(pod_command(&r.p,&req,r.t,r.in)==POD_OLD_OWNER);
    assert(cmd(&r,POD_RECOVER_MANUAL,0,-2,r.in.encoder)==POD_OK);
    assert(r.p.mode==POD_IDLE && !r.p.permit && !r.p.bridge_enabled && !r.p.phase_known);
    assert(cmd(&r,POD_PROBE_REFERENCE,3,2,1+32*13)==POD_NO_REFERENCE);
    assert(cmd(&r,POD_CLAIM,1000,-1,r.in.encoder)==POD_NO_REFERENCE);
    assert(cmd(&r,POD_CLAIM,1000,-2,r.in.encoder)==POD_OK);
    r.in.encoder_activity+=2;
    assert(!pod_tick(&r.p,++r.t,r.in) && r.p.fault==POD_MANUAL);
    ++r.in.invalid_edges;
    assert(cmd(&r,POD_RECOVER_MANUAL,1,-4,r.in.encoder)==POD_TRIP && !r.p.permit);
    for (int f=POD_RAIL;f<=POD_HARDWARE;++f) {
        if (f==POD_MANUAL) continue;
        prepare_probe(&r,1,0,0,1); pod_trip(&r.p,(enum pod_fault)f);
        assert(cmd(&r,POD_RECOVER_MANUAL,0,-1,r.in.encoder)==POD_TRIP && !r.p.permit);
    }
}

static void probe_claim_deadlines(void) {
    for (unsigned wrap = 0; wrap <= 1; ++wrap) {
        uint32_t start = wrap ? UINT32_MAX - 51u : 17u;
        for (unsigned phase = 0; phase < POD_PHASE_COUNT; ++phase) {
            /* Exercise the same boundaries through timer rollover. Winding
             * enable is two ms before the first requested powered STEP. */
            unsigned delay = POD_PROBE_ENGAGE_MS - POD_WAKE_MS - phase - POD_ENABLE_MS;
            for (unsigned scenario = 0; scenario < 6; ++scenario) {
                rig r;
                init(&r, start);
                r.p.clutch_monitored = true;
                r.in.clutch = POD_CL_ENGAGED;
                r.physical = r.spindle = (int)phase;
                r.in.encoder = r.spindle * 17 / 75;
                assert(cmd(&r, POD_CLAIM, 600, -1, r.in.encoder) == POD_OK);
                step(&r, delay - 1u, true);
                assert(cmd(&r, POD_RENEW, 1500, 0, 0) == POD_OK);
                if (scenario >= 4) {
                    step(&r, scenario == 4 ? 1u : 205u, true);
                    assert(cmd(&r, POD_PROBE_REFERENCE, 1, 2, 1+(int)phase) == POD_NO_REFERENCE);
                    assert(!r.p.permit && !r.p.bridge_enabled && !r.preloads && !r.edges);
                    continue;
                }
                assert(cmd(&r, POD_PROBE_REFERENCE, 1, 2, 1+(int)phase) == POD_OK);
                if (scenario == 1) {
                    r.t += POD_WAKE_MS; /* first wake tick arrives one ms late */
                } else if (scenario == 2) {
                    step(&r, POD_WAKE_MS + phase - 1u, true);
                    ++r.t; /* actual winding-enable tick arrives late */
                } else if (scenario == 3) {
                    step(&r, POD_WAKE_MS + phase, true);
                    assert(r.p.bridge_enabled);
                    r.t += POD_ENABLE_MS; /* first powered edge would be late */
                }
                step(&r, 100, true);
                if (scenario == 0) {
                    assert(r.p.mode == POD_HOLD && r.edges == 1 && r.engagements == 1);
                } else {
                    assert(r.p.fault == POD_CLOCK && !r.p.permit && !r.p.bridge_enabled && !r.edges);
                    assert(r.engagements == (scenario == 3 ? 1u : 0u));
                }
            }
        }
    }
    puts("Claim-to-winding deadline: 384 cases, all preload phases, late queue/wake/enable/first step, renewal and uint32 rollover.");
}

int main(void) {
    probe_claim_deadlines();
    probe_recovery();
    recover_manual_only();
    guarded_takeover();
    optical_departure_latency();
    nominal(500);
    nominal(UINT32_MAX - 100u);
    normal_release();
    faults();
    power_cycles();
    backlash_reversals();
    puts("pod core: forward/reverse, replay, clock wrap, boot/owner fencing, reference, window, "
         "96 phase-checked cycles, 240 characterized-play rail cycles, lease loss, rail, driver, encoder, manual movement, stall and late ticks "
         "passed");
    return 0;
}
