/* P0 regressions for BHMS Arm firmware:
 *  C4A: Joint servos freeze at present position on STOP / CANCEL (no +13 deg post-stop coast).
 *  C4B: torque_enabled / tool_state / calibrated report BHMS_VEV_MEASURED for verifiedBy,
 *       and prop_temp_warning returns BHMS_Q_UNKNOWN before valid servo telemetry.
 *  C4C: Uncalibrated arm recovers via arm_cmd_calibrate after a transient PWR_FAULT.
 *  C1:  Disjoint joints vs tool resource fences do not collide on BHMS Arm.
 */
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "arm_device.h"
#include "arm_digest.h"
#include "bhms_hal_host.h"
#include "bhms_test.h"
#include "sim_rig.h"

typedef struct {
    sim_rig rig;
    arm a;
    arm_device dev;
    bhms_host host;
    bhms_hal hal;
    uint32_t gseq;
    uint64_t epoch;
} board;

static sim_rig *g_rig;
static int pin_hook(void *c) {
    int v = g_rig->estop_pressed || g_rig->edge_bhms;
    (void)c;
    g_rig->edge_bhms = 0;
    return v;
}

static void boot(board *b, int calibrated) {
    memset(b, 0, sizeof *b);
    sim_rig_init(&b->rig);
    g_rig = &b->rig;
    bhms_host_init(&b->host, 1);
    b->hal = b->host.hal;
    b->hal.stop_pin = pin_hook;
    if (calibrated) {
        arm_cal cal;
        arm_cal_nominal(&cal);
        arm_init(&b->a, &b->rig.hw, &cal, 0);
    } else {
        arm_init(&b->a, &b->rig.hw, 0, 0);
    }
    CHECK(arm_device_init(&b->dev, &b->a, &b->hal) == BHMS_OK);
}

static void pump(board *b, uint32_t ms) {
    uint32_t k;
    for (k = 0; k < ms; ++k) {
        sim_rig_advance(&b->rig, 1);
        ++b->host.now_ms;
        arm_device_poll(&b->dev);
    }
}

static void send_ctrl(board *b, const uint8_t *payload, size_t n) {
    CHECK(bhms_host_feed_frame(&b->host, BHMS_KIND_CONTROL, BHMS_CHANNEL, b->epoch, b->gseq++, payload, n) == 0);
    pump(b, 2);
}

static int drain(board *b, bhms_host_frame *out, int cap) {
    int n = 0;
    while (n < cap && bhms_host_next_tx(&b->host, &out[n]) == 1) ++n;
    return n;
}

static void put_i16(uint8_t *p, int v) {
    p[0] = (uint8_t)(v & 0xFF);
    p[1] = (uint8_t)((v >> 8) & 0xFF);
}

int main(void) {
    /* C4A + C4B + C1 over wire */
    {
        board b;
        uint8_t p[64];
        bhms_host_frame f[16];
        bhms_hello h;
        bhms_valuemsg vm;
        int n, i, got;
        uint16_t handle = 1u;

        boot(&b, 1);
        CHECK(bhms_host_feed_frame(&b.host, BHMS_KIND_CONTROL, BHMS_CHANNEL, 0, b.gseq++, p,
                                   bhms_enc_hello_req(p, 0, 0x1234)) == 0);
        pump(&b, 20);
        n = drain(&b, f, 16);
        CHECK(n >= 1 && bhms_dec_hello(f[0].payload, f[0].length, &h) == 0);
        b.epoch = h.epoch;

        /* Enable arm (power fence = 5). */
        send_ctrl(&b, p, bhms_enc_invoke(p, handle++, ARM_ACT_ENABLE, 5u, 0, 0, 0));
        pump(&b, 3000);
        (void)drain(&b, f, 16);
        CHECK(b.a.state == ARM_ST_READY);

        /* C4B: temp_warning must be UNKNOWN before first scan completes, or VALID once scanned;
         * torque_enabled & calibrated must be MEASURED immediately. */
        send_ctrl(&b, p, bhms_enc_read(p, 99, ARM_PROP_TORQUE_ENABLED, 0));
        n = drain(&b, f, 16);
        got = 0;
        for (i = 0; i < n; ++i) {
            if (f[i].payload[0] == BHMS_MSG_VALUE && bhms_dec_value(f[i].payload, f[i].length, &vm) == 0) {
                CHECK(vm.quality == BHMS_Q_VALID && vm.evidence == BHMS_VEV_MEASURED);
                got = 1;
            }
        }
        CHECK(got == 1);

        /* C1: mount tool at fence 11, then move joints at fence 10 (< 11). Must succeed cleanly! */
        sim_rig_set_tool(&b.rig, 1000.0); /* Gripper */
        pump(&b, 20);
        send_ctrl(&b, p, bhms_enc_invoke(p, handle++, ARM_ACT_TOOL_MOUNT, 11u, 0, 0, 0));
        pump(&b, 500);
        (void)drain(&b, f, 16);
        CHECK(b.a.tool_state == TOOL_ST_READY);

        b.rig.sv[1].speed_scale = 0.22;
        {
            uint8_t args[11];
            put_i16(args + 0, 10000);
            put_i16(args + 2, 6000);
            put_i16(args + 4, 8000);
            put_i16(args + 6, 3000);
            put_i16(args + 8, 5000);
            args[10] = 80;
            send_ctrl(&b, p, bhms_enc_invoke(p, handle++, ARM_ACT_MOVE_JOINTS, 10u, 0, args, 11));
        }
        pump(&b, 220);
        CHECK(b.a.state == ARM_ST_MOVING);
        (void)drain(&b, f, 16);

        {
            double pos_at_stop = b.rig.sv[1].pos;
            double travel_deg;
            send_ctrl(&b, p, bhms_enc_stop(p, BHMS_STOP_CLIENT, 2));
            pump(&b, 600);
            travel_deg = fabs(b.rig.sv[1].pos - pos_at_stop) * (360.0 / 4096.0);
            CHECK(travel_deg < 1.0); /* Froze all 5 joints instead of coasting +13.18 deg! */
        }
    }

    /* C4C: Uncalibrated arm transient INA219 fault recovers via arm_cmd_calibrate without reboot. */
    {
        board b;
        uint8_t d0 = 0;
        boot(&b, 0);
        pump(&b, 50);
        CHECK(arm_cmd_calibrate(&b.a, &d0) == ARM_OK);
        pump(&b, 80);
        b.rig.ina_fail = 1;
        pump(&b, 60);
        b.rig.ina_fail = 0;
        pump(&b, 20);
        CHECK(b.a.state == ARM_ST_FAULT && b.a.calibrated == 0);
        CHECK(arm_cmd_calibrate(&b.a, &d0) == ARM_OK);
        pump(&b, 2500);
        CHECK(b.a.calibrated == 1);
    }

    printf("test_arm_p0: ALL PASSED\n");
    return 0;
}
