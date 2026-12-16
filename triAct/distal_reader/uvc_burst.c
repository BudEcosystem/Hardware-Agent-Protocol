/* Enrolled, single-planar UB0240 MJPEG. Accept stdout only on successful exit.
 */
#define _POSIX_C_SOURCE 200809L
#include "uvc_io.h"
#include <inttypes.h>
#include <limits.h>
#include <linux/videodev2.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

struct mapped {
  void *data;
  size_t size;
};
struct setting {
  const char *name;
  uint32_t id;
  bool required;
  bool fixed;
  int fixed_value;
  bool supplied;
  int value;
};
#define SPEC(n, i, r, f, v)                                                    \
  { .name = n, .id = i, .required = r, .fixed = f, .fixed_value = v }
static struct setting controls[] = {
    SPEC("focus_auto", V4L2_CID_FOCUS_AUTO, true, true, 0),
    SPEC("exposure_auto", V4L2_CID_EXPOSURE_AUTO, true, true,
         V4L2_EXPOSURE_MANUAL),
    SPEC("autogain", V4L2_CID_AUTOGAIN, false, true, 0),
    SPEC("exposure_auto_priority", V4L2_CID_EXPOSURE_AUTO_PRIORITY, false, true,
         0),
    SPEC("auto_white_balance", V4L2_CID_AUTO_WHITE_BALANCE, false, true, 0),
    SPEC("hue_auto", V4L2_CID_HUE_AUTO, false, true, 0),
    SPEC("autobrightness", V4L2_CID_AUTOBRIGHTNESS, false, true, 0),
    SPEC("focus", V4L2_CID_FOCUS_ABSOLUTE, true, false, 0),
    SPEC("exposure_100us", V4L2_CID_EXPOSURE_ABSOLUTE, true, false, 0),
    SPEC("gain", V4L2_CID_GAIN, true, false, 0),
    SPEC("sharpness", V4L2_CID_SHARPNESS, false, false, 0),
    SPEC("zoom_absolute", V4L2_CID_ZOOM_ABSOLUTE, false, false, 0),
    SPEC("brightness", V4L2_CID_BRIGHTNESS, false, false, 0),
    SPEC("contrast", V4L2_CID_CONTRAST, false, false, 0),
    SPEC("saturation", V4L2_CID_SATURATION, false, false, 0),
    SPEC("gamma", V4L2_CID_GAMMA, false, false, 0),
    SPEC("hue", V4L2_CID_HUE, false, false, 0),
    SPEC("white_balance_temperature", V4L2_CID_WHITE_BALANCE_TEMPERATURE, false,
         false, 0),
    SPEC("backlight_compensation", V4L2_CID_BACKLIGHT_COMPENSATION, false,
         false, 0),
    SPEC("power_line_frequency", V4L2_CID_POWER_LINE_FREQUENCY, false, false,
         0),
    SPEC("hflip", V4L2_CID_HFLIP, false, false, 0),
    SPEC("vflip", V4L2_CID_VFLIP, false, false, 0),
    SPEC("rotate", V4L2_CID_ROTATE, false, false, 0),
    SPEC("pan_absolute", V4L2_CID_PAN_ABSOLUTE, false, false, 0),
    SPEC("tilt_absolute", V4L2_CID_TILT_ABSOLUTE, false, false, 0),
    SPEC("wide_dynamic_range", V4L2_CID_WIDE_DYNAMIC_RANGE, false, false, 0),
};
#define COUNT (sizeof controls / sizeof controls[0])
#define MAX_JPEG 32000000U
static void reject(const char *why) {
  fprintf(stderr, "%s\n", why);
  exit(1);
}
static void syserr(const char *what) {
  perror(what);
  exit(1);
}
static int call(int fd, unsigned long op, void *arg) {
  int r;
  do {
    r = video_ioctl(fd, op, arg);
  } while (r < 0 && errno == EINTR);
  return r;
}
static void checked(int fd, unsigned long op, void *arg, const char *name) {
  if (call(fd, op, arg) < 0)
    syserr(name);
}
static int64_t now_ns(void) {
  struct timespec t;
  if (clock_gettime(CLOCK_MONOTONIC, &t))
    syserr("monotonic clock");
  return (int64_t)t.tv_sec * 1000000000LL + t.tv_nsec;
}
static int number(const char *s, int lo, int hi) {
  char *end;
  errno = 0;
  long v = strtol(s, &end, 10);
  if (errno || s == end || *end || v < lo || v > hi)
    reject("Invalid capture parameter");
  return (int)v;
}
static void capabilities(int fd) {
  if (!video_fd(fd))
    reject("Expected an opened V4L2 character device");
  struct v4l2_capability caps = {0};
  checked(fd, VIDIOC_QUERYCAP, &caps, "QUERYCAP");
  uint32_t f = caps.capabilities & V4L2_CAP_DEVICE_CAPS ? caps.device_caps
                                                        : caps.capabilities;
  if (strncmp((char *)caps.driver, "uvcvideo", sizeof caps.driver) ||
      strncmp((char *)caps.bus_info, "usb-", 4) ||
      !(f & V4L2_CAP_VIDEO_CAPTURE) || !(f & V4L2_CAP_STREAMING))
    reject("Expected an identified, streaming USB video interface");
}
static void mode(int fd, bool set, bool inspect) {
  struct v4l2_format fmt = {.type = V4L2_BUF_TYPE_VIDEO_CAPTURE};
  if (set) {
    fmt.fmt.pix.width = 3264;
    fmt.fmt.pix.height = 2448;
    fmt.fmt.pix.pixelformat = V4L2_PIX_FMT_MJPEG;
    fmt.fmt.pix.field = V4L2_FIELD_ANY;
    checked(fd, VIDIOC_S_FMT, &fmt, "S_FMT");
  }
  checked(fd, VIDIOC_G_FMT, &fmt, "G_FMT");
  struct v4l2_streamparm parm = {.type = fmt.type};
  checked(fd, VIDIOC_G_PARM, &parm, "G_PARM");
  if (set) {
    if (!(parm.parm.capture.capability & V4L2_CAP_TIMEPERFRAME))
      reject("Camera cannot set the registered frame interval");
    parm.parm.capture.timeperframe = (struct v4l2_fract){1, 30};
    checked(fd, VIDIOC_S_PARM, &parm, "S_PARM");
    checked(fd, VIDIOC_G_PARM, &parm, "G_PARM");
  }
  struct v4l2_fract p = parm.parm.capture.timeperframe;
  if (inspect) {
    printf("\"width\":%u,\"height\":%u,\"fourcc\":%u,\"period\":[%u,%u],",
           fmt.fmt.pix.width, fmt.fmt.pix.height, fmt.fmt.pix.pixelformat,
           p.numerator, p.denominator);
    return;
  }
  if (fmt.fmt.pix.width != 3264 || fmt.fmt.pix.height != 2448 ||
      fmt.fmt.pix.pixelformat != V4L2_PIX_FMT_MJPEG ||
      fmt.fmt.pix.field != V4L2_FIELD_NONE || !p.numerator ||
      (uint64_t)p.numerator * 30 != p.denominator)
    reject("Registered MJPEG size, progressive field or frame period differs "
           "from readback");
}
static void setting_args(int argc, char **argv) {
  for (int k = 0; k < argc; ++k) {
    char *eq = strchr(argv[k], '=');
    size_t n = eq ? (size_t)(eq - argv[k]) : 0;
    size_t i = 0;
    while (i < COUNT && !(strlen(controls[i].name) == n &&
                          !strncmp(argv[k], controls[i].name, n)))
      ++i;
    if (!eq || i == COUNT || controls[i].supplied)
      reject("Unknown or duplicate camera control");
    controls[i].supplied = true;
    controls[i].value = number(eq + 1, INT_MIN, INT_MAX);
    if (controls[i].fixed && controls[i].value != controls[i].fixed_value)
      reject("Automatic imaging mode cannot be enrolled");
    if (controls[i].id == V4L2_CID_EXPOSURE_ABSOLUTE &&
        (controls[i].value < 1 || controls[i].value > 333))
      reject("Exposure exceeds the enrolled 30 fps frame period");
    if (controls[i].id == V4L2_CID_POWER_LINE_FREQUENCY &&
        controls[i].value == V4L2_CID_POWER_LINE_FREQUENCY_AUTO)
      reject("Enroll a fixed mains frequency");
  }
}
enum action { INVENTORY, PREFLIGHT, SET, VERIFY, PRINT };
static void control_pass(int fd, enum action action) {
  bool inspect = action == INVENTORY;
  bool comma = false;
  for (size_t i = 0; i < COUNT; ++i) {
    struct setting s = controls[i];
    struct v4l2_queryctrl q = {.id = s.id};
    int result = call(fd, VIDIOC_QUERYCTRL, &q);
    if (result < 0 && errno != EINVAL)
      syserr("QUERYCTRL");
    bool present = result == 0 && !(q.flags & V4L2_CTRL_FLAG_DISABLED);
    if (!present) {
      if (!inspect && (s.required || s.supplied))
        reject("Enrolled camera control is unavailable");
      continue;
    }
    if (!inspect && !s.supplied) {
      fprintf(stderr, "Supported control missing from enrollment: %s\n",
              s.name);
      exit(1);
    }
    if (!inspect &&
        ((q.flags & V4L2_CTRL_FLAG_WRITE_ONLY) || s.value < q.minimum ||
         s.value > q.maximum ||
         (q.step > 0 && ((int64_t)s.value - q.minimum) % q.step != 0)))
      reject("Invalid or unreadable enrolled camera setting");
    if (action == PREFLIGHT)
      continue; /* Dependent controls become active in SET order. */
    struct v4l2_control v = {.id = s.id, .value = s.value};
    if (!inspect) {
      if (q.flags & (V4L2_CTRL_FLAG_INACTIVE | V4L2_CTRL_FLAG_WRITE_ONLY))
        reject("Control inactive or cannot be read back");
      if (action == SET && !(q.flags & V4L2_CTRL_FLAG_READ_ONLY))
        checked(fd, VIDIOC_S_CTRL, &v, s.name);
    }
    bool readable = !(q.flags & V4L2_CTRL_FLAG_WRITE_ONLY) &&
                    call(fd, VIDIOC_G_CTRL, &v) == 0;
    if (!inspect && (!readable || v.value != s.value)) {
      fprintf(stderr, "Manual readback differs: %s\n", s.name);
      exit(1);
    }
    if (action == PRINT || inspect) {
      printf("%s\"%s\":", comma ? "," : "", s.name);
      comma = true;
      if (inspect) {
        printf("{\"min\":%d,\"max\":%d,\"step\":%d,\"flags\":%u,\"required\":%"
               "s,\"value\":",
               q.minimum, q.maximum, q.step, q.flags,
               s.required ? "true" : "false");
        if (readable)
          printf("%d", v.value);
        else
          fputs("null", stdout);
        putchar('}');
      } else
        printf("%d", v.value);
    }
  }
}
int main(int argc, char **argv) {
  if (argc < 3)
    reject("usage: uvc-burst inspect fd | capture fd settle_ms pipeline_ms "
           "cadence_tolerance_us name=value ...");
  bool inspect = !strcmp(argv[1], "inspect");
  if (!inspect && strcmp(argv[1], "capture"))
    reject("Unknown UVC operation");
  int fd = number(argv[2], 0, INT_MAX);
  capabilities(fd);
  if (inspect) {
    if (argc != 3)
      reject("Unexpected inventory arguments");
    printf("{\"backend\":\"%s\",", BACKEND);
    mode(fd, false, true);
    fputs("\"controls\":{", stdout);
    control_pass(fd, INVENTORY);
    puts("}}");
    return fflush(stdout) != 0;
  }
  if (argc < 11)
    reject("Missing capture registration");
  int64_t settle = (int64_t)number(argv[3], 0, 3000) * 1000000LL,
          latency = (int64_t)number(argv[4], 1, 1000) * 1000000LL;
  int64_t jitter = (int64_t)number(argv[5], 1, 16000) * 1000LL;
  setting_args(argc - 6, argv + 6);
  control_pass(fd, PREFLIGHT);
  mode(fd, true, false);
  control_pass(fd, SET);
  printf("UVC2 "
         "{\"backend\":\"%s\",\"width\":3264,\"height\":2448,\"fourcc\":"
         "\"MJPG\",\"period\":[1,30],\"controls\":{",
         BACKEND);
  control_pass(fd, PRINT);
  puts("}}");
  struct v4l2_requestbuffers req = {.count = 4,
                                    .type = V4L2_BUF_TYPE_VIDEO_CAPTURE,
                                    .memory = V4L2_MEMORY_MMAP};
  checked(fd, VIDIOC_REQBUFS, &req, "REQBUFS");
  if (req.count < 2 || req.count > 32)
    reject("Unexpected capture buffer count");
  struct mapped buffers[32];
  for (unsigned i = 0; i < req.count; ++i) {
    struct v4l2_buffer b = {.type = req.type, .memory = req.memory, .index = i};
    checked(fd, VIDIOC_QUERYBUF, &b, "QUERYBUF");
    if (!b.length || b.length > MAX_JPEG)
      reject("Invalid camera buffer length");
    buffers[i] = (struct mapped){video_map(fd, b.length, b.m.offset), b.length};
    if (buffers[i].data == MAP_FAILED)
      syserr("mmap");
    checked(fd, VIDIOC_QBUF, &b, "QBUF");
  }
  enum v4l2_buf_type type = req.type;
  checked(fd, VIDIOC_STREAMON, &type, "STREAMON");
  int64_t start = now_ns(), previous_stamp = 0, first = 0;
  uint32_t previous_sequence = 0, seen = 0, accepted = 0;
  while (accepted < 2) {
    int64_t remaining = (start + 4200000000LL - now_ns()) / 1000000;
    if (remaining <= 0)
      reject("Timed out before two qualified fresh frames");
    struct pollfd pf = {.fd = fd, .events = POLLIN};
    int ready = video_poll(&pf, (int)remaining);
    if (ready < 0 && errno == EINTR)
      continue;
    if (ready <= 0 || !(pf.revents & POLLIN) ||
        (pf.revents & (POLLERR | POLLHUP | POLLNVAL)))
      reject("UVC stream unavailable");
    struct v4l2_buffer b = {.type = type, .memory = req.memory};
    if (call(fd, VIDIOC_DQBUF, &b) < 0) {
      if (errno == EAGAIN)
        continue;
      syserr("DQBUF");
    }
    int64_t observed = now_ns();
    if (b.timestamp.tv_sec < 0 ||
        b.timestamp.tv_sec > observed / 1000000000LL ||
        b.timestamp.tv_usec < 0 || b.timestamp.tv_usec >= 1000000)
      reject("Invalid buffer clock");
    int64_t stamp = (int64_t)b.timestamp.tv_sec * 1000000000LL +
                    b.timestamp.tv_usec * 1000LL;
    uint32_t src = b.flags & V4L2_BUF_FLAG_TSTAMP_SRC_MASK;
    if (b.index >= req.count || !b.bytesused ||
        b.bytesused > buffers[b.index].size || b.flags & V4L2_BUF_FLAG_ERROR ||
        (b.flags & V4L2_BUF_FLAG_TIMESTAMP_MASK) !=
            V4L2_BUF_FLAG_TIMESTAMP_MONOTONIC ||
        (src != V4L2_BUF_FLAG_TSTAMP_SRC_EOF &&
         src != V4L2_BUF_FLAG_TSTAMP_SRC_SOE) ||
        stamp <= 0 || stamp > observed ||
        (seen &&
         (stamp <= previous_stamp || b.sequence != previous_sequence + 1u)))
      reject("Unreliable camera timestamp, data or sequence");
    ++seen;
    if (seen > 2 && stamp >= start + settle + latency &&
        observed - stamp <= latency) {
      if (accepted && llabs(stamp - first - 33333333LL) > jitter)
        reject("Camera cadence changed during measurement");
      printf("FRAME %u %" PRId64 " %" PRId64 " %" PRId64 " %u %u\n", b.sequence,
             stamp, start, observed, b.flags, b.bytesused);
      if (fwrite(buffers[b.index].data, 1, b.bytesused, stdout) != b.bytesused)
        syserr("Frame transfer");
      ++accepted;
      first = stamp;
    }
    previous_stamp = stamp;
    previous_sequence = b.sequence;
    checked(fd, VIDIOC_QBUF, &b, "QBUF");
  }
  mode(fd, false, false);
  control_pass(fd, VERIFY);
  checked(fd, VIDIOC_STREAMOFF, &type, "STREAMOFF");
  for (unsigned i = 0; i < req.count; ++i)
    if (video_unmap(buffers[i].data, buffers[i].size))
      syserr("munmap");
  req.count = 0;
  checked(fd, VIDIOC_REQBUFS, &req, "release capture buffers");
  return fflush(stdout) != 0;
}
