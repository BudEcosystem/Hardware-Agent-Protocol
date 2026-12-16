/* Test backend for this project's capture helper. It accepts only the test's
 * regular corpus fd and implements the small V4L2 contract in memory. No
 * forwarding, device opening, syscall interception or kernel component. */
#define _POSIX_C_SOURCE 200809L
#include "../uvc_io.h"
#include <linux/videodev2.h>
#include <stdlib.h>
#include <string.h>
#define SLOTS 4
static struct {
  char scenario[64];
  unsigned char *jpg[2], *buf[SLOTS];
  unsigned len[2], capacity, count, maps, reads;
  int on, interrupted, busy;
  int64_t start;
  struct v4l2_format fmt;
  struct v4l2_fract period;
  uint32_t queued;
} f;
struct knob {
  uint32_t id;
  int value;
};
static struct knob knobs[] = {
    {V4L2_CID_FOCUS_AUTO, 1},
    {V4L2_CID_FOCUS_ABSOLUTE, 12},
    {V4L2_CID_EXPOSURE_AUTO, 0},
    {V4L2_CID_EXPOSURE_ABSOLUTE, 36},
    {V4L2_CID_GAIN, 2},
    {V4L2_CID_AUTOGAIN, 1},
    {V4L2_CID_SHARPNESS, 7},
    {V4L2_CID_ZOOM_ABSOLUTE, 100},
    {V4L2_CID_CONTRAST, 7},
    {V4L2_CID_AUTO_WHITE_BALANCE, 1},
    {V4L2_CID_WHITE_BALANCE_TEMPERATURE, 3600},
};
static int test(const char *s) { return strcmp(f.scenario, s) == 0; }
static int refused(int reason) {
  errno = reason;
  return -1;
}
static int64_t clock_ns(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return (int64_t)t.tv_sec * 1000000000LL + t.tv_nsec;
}
int video_fd(int fd) {
  struct stat st;
  if (fstat(fd, &st) || !S_ISREG(st.st_mode))
    return 0;
  FILE *fp = fdopen(dup(fd), "rb");
  char line[80];
  if (!fp)
    return 0;
  if (!fgets(line, sizeof line, fp) || strcmp(line, "TRIACT_TEST_ONLY\n") ||
      !fgets(f.scenario, sizeof f.scenario, fp))
    return 0;
  f.scenario[strcspn(f.scenario, "\n")] = 0;
  if (!fgets(line, sizeof line, fp) ||
      sscanf(line, "%u %u", &f.len[0], &f.len[1]) != 2)
    return 0;
  for (int i = 0; i < 2; ++i) {
    if (!f.len[i] || f.len[i] > 32000000)
      return 0;
    f.jpg[i] = malloc(f.len[i]);
    if (!f.jpg[i] || fread(f.jpg[i], 1, f.len[i], fp) != f.len[i])
      return 0;
  }
  fclose(fp);
  f.capacity = f.len[0] > f.len[1] ? f.len[0] : f.len[1];
  f.period = (struct v4l2_fract){1, 15};
  f.fmt.type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
  f.fmt.fmt.pix.width = 640;
  f.fmt.fmt.pix.height = 480;
  f.fmt.fmt.pix.pixelformat = V4L2_PIX_FMT_YUYV;
  f.fmt.fmt.pix.field = V4L2_FIELD_NONE;
  return 1;
}
static struct knob *knob(uint32_t id) {
  for (size_t i = 0; i < sizeof knobs / sizeof knobs[0]; ++i)
    if (knobs[i].id == id)
      return &knobs[i];
  return NULL;
}
int video_ioctl(int fd, unsigned long request, void *arg) {
  (void)fd;
  if (test("inspect_only") && request != VIDIOC_QUERYCAP &&
      request != VIDIOC_QUERYCTRL && request != VIDIOC_G_CTRL &&
      request != VIDIOC_G_FMT && request != VIDIOC_G_PARM)
    return refused(EACCES);
  if (request == VIDIOC_QUERYCAP) {
    struct v4l2_capability *c = arg;
    strcpy((char *)c->driver, test("wrong_driver") ? "other" : "uvcvideo");
    strcpy((char *)c->bus_info, "usb-test-double");
    c->capabilities = V4L2_CAP_DEVICE_CAPS;
    c->device_caps = V4L2_CAP_VIDEO_CAPTURE | V4L2_CAP_STREAMING;
    return 0;
  }
  if (request == VIDIOC_S_FMT) {
    f.fmt = *(struct v4l2_format *)arg;
    f.fmt.fmt.pix.field = V4L2_FIELD_NONE;
    if (test("rounded_mode"))
      f.fmt.fmt.pix.width = 1280;
    return 0;
  }
  if (request == VIDIOC_G_FMT) {
    *(struct v4l2_format *)arg = f.fmt;
    return 0;
  }
  if (request == VIDIOC_S_PARM) {
    f.period = ((struct v4l2_streamparm *)arg)->parm.capture.timeperframe;
    if (test("rounded_fps"))
      f.period.denominator = 25;
    return 0;
  }
  if (request == VIDIOC_G_PARM) {
    struct v4l2_captureparm *p = &((struct v4l2_streamparm *)arg)->parm.capture;
    p->capability = V4L2_CAP_TIMEPERFRAME;
    p->timeperframe = f.period;
    if (test("fps_drift") && f.reads >= 3)
      p->timeperframe.denominator = 15;
    return 0;
  }
  if (request == VIDIOC_QUERYCTRL) {
    struct v4l2_queryctrl *q = arg;
    if (!knob(q->id))
      return refused(EINVAL);
    q->minimum = 0;
    q->maximum = 10000;
    q->step = 1;
    q->type = V4L2_CTRL_TYPE_INTEGER;
    if (test("readonly") && q->id == V4L2_CID_SHARPNESS)
      q->flags = V4L2_CTRL_FLAG_READ_ONLY;
    if (q->id == V4L2_CID_WHITE_BALANCE_TEMPERATURE &&
        knob(V4L2_CID_AUTO_WHITE_BALANCE)->value)
      q->flags = V4L2_CTRL_FLAG_INACTIVE;
    return 0;
  }
  if (request == VIDIOC_S_CTRL || request == VIDIOC_G_CTRL) {
    struct v4l2_control *v = arg;
    struct knob *k = knob(v->id);
    if (!k)
      return refused(EINVAL);
    if (request == VIDIOC_S_CTRL) {
      if (test("readonly") && v->id == V4L2_CID_SHARPNESS)
        return refused(EACCES);
      k->value = v->value;
    } else {
      v->value = k->value;
      if ((test("control_clamped") ||
           (test("control_drift") && f.reads >= 3)) &&
          v->id == V4L2_CID_SHARPNESS)
        ++v->value;
    }
    return 0;
  }
  if (request == VIDIOC_REQBUFS) {
    struct v4l2_requestbuffers *r = arg;
    if (r->count == 0)
      return f.on ? refused(EBUSY) : 0;
    f.count = r->count = SLOTS;
    return 0;
  }
  if (request == VIDIOC_QUERYBUF) {
    struct v4l2_buffer *b = arg;
    if (b->index >= f.count)
      return refused(EINVAL);
    b->length = f.capacity;
    b->m.offset = b->index;
    return 0;
  }
  if (request == VIDIOC_QBUF) {
    struct v4l2_buffer *b = arg;
    if (b->index >= f.count || (f.queued & (1u << b->index)))
      return refused(EINVAL);
    f.queued |= 1u << b->index;
    return 0;
  }
  if (request == VIDIOC_STREAMON) {
    if (f.maps != SLOTS || f.queued != 15u)
      return refused(EINVAL);
    f.on = 1;
    f.start = clock_ns();
    return 0;
  }
  if (request == VIDIOC_STREAMOFF) {
    if (!f.on)
      return refused(EINVAL);
    f.on = 0;
    return 0;
  }
  if (request == VIDIOC_DQBUF) {
    if (!f.on)
      return refused(EINVAL);
    if (test("retries") && !f.busy++) {
      return refused(EAGAIN);
    }
    if (test("unplug") && f.reads == 2)
      return refused(ENODEV);
    struct v4l2_buffer *b = arg;
    unsigned idx = f.reads % SLOTS;
    unsigned img = test("replayed_bytes") ? 0 : f.reads % 2;
    if (!(f.queued & (1u << idx)))
      return refused(EINVAL);
    f.queued &= ~(1u << idx);
    memcpy(f.buf[idx], f.jpg[img], f.len[img]);
    b->index = idx;
    b->bytesused = test("overflow") ? f.capacity + 1 : f.len[img];
    b->flags = V4L2_BUF_FLAG_TIMESTAMP_MONOTONIC | V4L2_BUF_FLAG_TSTAMP_SRC_SOE;
    if (test("bad_clock"))
      b->flags = V4L2_BUF_FLAG_TIMESTAMP_UNKNOWN;
    if (test("bad_source"))
      b->flags = V4L2_BUF_FLAG_TIMESTAMP_MONOTONIC | (2u << 16);
    if (test("error_buffer"))
      b->flags |= V4L2_BUF_FLAG_ERROR;
    int64_t ts = f.start + ((int64_t)f.reads + 1) *
                               (test("slow_cadence") ? 50000000 : 33333333);
    if (test("stale_clock"))
      ts = f.start - 500000000;
    if (test("future_clock"))
      ts += 1000000000;
    b->timestamp.tv_sec = ts / 1000000000;
    b->timestamp.tv_usec = ts % 1000000000 / 1000;
    b->sequence = test("repeat_sequence") ? 0
                  : test("rollover")      ? UINT32_MAX - 2 + f.reads
                                          : f.reads;
    ++f.reads;
    return 0;
  }
  return refused(EINVAL);
}
int video_poll(struct pollfd *p, int ms) {
  if (test("timeout"))
    return 0;
  if (test("hung_up")) {
    p->revents = POLLHUP;
    return 1;
  }
  if (test("retries") && !f.interrupted++)
    return refused(EINTR);
  int64_t due = f.start + ((int64_t)f.reads + 1) *
                              (test("slow_cadence") ? 50000000 : 33333333);
  if (due - clock_ns() > (int64_t)ms * 1000000)
    return 0;
  struct timespec t = {.tv_sec = due / 1000000000, .tv_nsec = due % 1000000000};
  while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &t, NULL) == EINTR) {
  }
  p->revents = POLLIN;
  return 1;
}
void *video_map(int fd, size_t length, off_t slot) {
  (void)fd;
  if (slot < 0 || slot >= SLOTS || length != f.capacity || f.buf[slot])
    return MAP_FAILED;
  f.buf[slot] = malloc(length);
  if (!f.buf[slot])
    return MAP_FAILED;
  ++f.maps;
  return f.buf[slot];
}
int video_unmap(void *p, size_t length) {
  if (f.on || length != f.capacity)
    return refused(EINVAL);
  free(p);
  return 0;
}
