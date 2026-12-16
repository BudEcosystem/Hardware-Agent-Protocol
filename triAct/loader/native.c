#define _DEFAULT_SOURCE
#include "loader.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

#include "dock_fixture.h"

typedef struct {
  dock_fixture dock;
  int input, output, aux, permit_fd, last_permit;
  int trace_fd, previous_trace;
  loader *machine;
  const char *sensors, *motion, *actuator;
  char index_path[PATH_MAX], index_tmp[PATH_MAX];
} ports;
static volatile sig_atomic_t stopping;
static int close_permit_fd = -1;
static void signal_stop(int signal_number) {
  (void)signal_number;
  stopping = 1;
}
static void close_permit(void) {
  if (close_permit_fd >= 0) {
    if (pwrite(close_permit_fd, "0", 1, 0) != 1)
      perror("close AUX permit witness");
    (void)close(close_permit_fd);
  }
}
static void publish_permit(ports *p, bool allowed) {
  if (p->permit_fd < 0 || p->last_permit == (int)allowed)
    return;
  if (pwrite(p->permit_fd, allowed ? "1" : "0", 1, 0) != 1) {
    perror("AUX permit witness");
    exit(2);
  }
  p->last_permit = (int)allowed;
}
static uint32_t sample(ports *p);
static uint32_t millis(void) {
  struct timespec t;
  if (clock_gettime(CLOCK_MONOTONIC, &t))
    exit(2);
  return (uint32_t)((uint64_t)t.tv_sec * 1000u +
                    (unsigned long)t.tv_nsec / 1000000u);
}
static int raw_port(const char *path) {
  int fd = open(path, O_RDWR | O_NOCTTY | O_NONBLOCK);
  struct termios term;
  if (fd < 0 || tcgetattr(fd, &term)) {
    perror(path);
    exit(2);
  }
  cfmakeraw(&term);
  cfsetispeed(&term, B115200);
  cfsetospeed(&term, B115200);
  term.c_cflag |= CLOCAL | CREAD;
  if (tcsetattr(fd, TCSANOW, &term)) {
    perror(path);
    exit(2);
  }
  return fd;
}
static bool transfer_fd(int fd, void *buf, unsigned n, bool writing,
                        uint32_t limit, ports *watch, bool mutation) {
  unsigned offset = 0;
  while (offset < n) {
    int remaining = (int32_t)(limit - millis());
    if (remaining <= 0 || stopping)
      return false;
    if (watch) {
      uint32_t s = sample(watch);
      if (mutation && !loader_aux_permitted(watch->machine, s))
        return false;
      if (remaining > 2)
        remaining = 2;
    }
    struct pollfd p = {fd, writing ? POLLOUT : POLLIN, 0};
    if (poll(&p, 1, remaining) < 0) {
      if (errno == EINTR)
        continue;
      return false;
    }
    if (!p.revents && watch)
      continue;
    if (!(p.revents & (writing ? POLLOUT : POLLIN)))
      return false;
    ssize_t r = writing ? write(fd, (uint8_t *)buf + offset, n - offset)
                        : read(fd, (uint8_t *)buf + offset, n - offset);
    if (r < 0 && (errno == EINTR || errno == EAGAIN))
      continue;
    if (r <= 0)
      return false;
    offset += (unsigned)r;
  }
  return true;
}
static uint32_t read_word(const char *path) {
  if (!path)
    return 0;
  FILE *f = fopen(path, "r");
  if (!f)
    return 0;
  char text[60], *end = NULL;
  unsigned long value = 0;
  if (fgets(text, sizeof text, f)) {
    errno = 0;
    value = strtoul(text, &end, 0);
    while (end && (*end == ' ' || *end == '\r' || *end == '\n'))
      end++;
    if (!end || *end || errno || value > UINT32_MAX)
      value = 0;
  }
  fclose(f);
  return (uint32_t)value;
}
static uint32_t sense(ports *p) {
  uint32_t s = read_word(p->sensors);
  if (p->motion) {
    uint32_t ok = BIT(S_MOTION);
    /* No local switch bank is attached in the standalone pod-only fixture. */
    if (!p->sensors)
      s |= BIT(S_CHAIN);
    s = (s & ~ok) | (read_word(p->motion) == 1 ? ok : 0);
  }
  dock_sample(&p->dock, millis(), p->machine, s);
  if (p->dock.fd >= 0) {
    uint8_t record[16];
    uint32_t heartbeat = 0;
    bool live = pread(p->dock.fd, record, sizeof(record), 0) == sizeof(record);
    if (live)
      memcpy(&heartbeat, record + 12, sizeof(heartbeat));
    bool upstream = live && (s & BIT(S_MOTION)) && record[1] == 0 &&
                    millis() - heartbeat < 80u;
    s &= ~(BIT(S_MOTION) | BIT(S_AUX_SUPPLY));
    s |= BIT(S_SPLIT_SUPPLY);
    if (upstream && p->dock.state == DOCK_CLEAR && record[9] == 1 &&
        record[0] == 0)
      s |= BIT(S_AUX_SUPPLY);
    if (upstream && p->dock.state == DOCK_HELD && record[9] == 2 &&
        record[0] == 1)
      s |= BIT(S_MOTION);
    if (upstream && !(s & BIT(S_MOTION)))
      s &= ~BIT(S_STAGE_SAFE);
  }
  return s;
}
static uint32_t sample(ports *p) {
  uint32_t s = sense(p);
  loader_tick(p->machine, millis(), s);
  bool auxiliary = loader_aux_permitted(p->machine, s);
  publish_permit(p, auxiliary);
  if (p->trace_fd >= 0) {
    int glass = (s & BIT(S_MOTION)) != 0;
    int condenser = (s & BIT(S_AUX_SUPPLY)) != 0;
    int held = p->dock.state == DOCK_HELD;
    int state = glass | (condenser << 1) | ((int)auxiliary << 2) |
                (held << 3) | ((int)p->machine->action << 4);
    if (state != p->previous_trace) {
      if (dprintf(p->trace_fd, "%u,%d,%d,%d,%d,%u\n", millis(), glass, condenser,
                  (int)auxiliary, held, (unsigned)p->machine->action) < 0)
        exit(2);
      p->previous_trace = state;
    }
  }
  return s;
}
static bool aux(void *ctx, const uint8_t q[32], uint8_t r[64]) {
  ports *p = ctx;
  const uint32_t until = millis() + 43u;
  tcflush(p->aux, TCIFLUSH);
  uint8_t out[32];
  memcpy(out, q, 32);
  bool mutation = q[3] != 1 && q[3] != 6;
  if (!transfer_fd(p->aux, out, 32, true, until, p, mutation) ||
      !transfer_fd(p->aux, r, 64, false, until, p, mutation))
    return false;
  return !mutation || loader_aux_permitted(p->machine, sense(p));
}
static void index_pins(void *ctx, uint8_t outputs) {
  ports *p = ctx;
  if (!p->actuator)
    return;
  FILE *f = fopen(p->index_tmp, "w");
  if (!f)
    return;
  fprintf(f, "%u\n", (unsigned)outputs);
  if (!fclose(f))
    (void)rename(p->index_tmp, p->index_path);
}
static void drive(void *ctx, enum action a, unsigned slot) {
  ports *p = ctx;
  if (!p->actuator)
    return;
  FILE *f = fopen(p->actuator, "w");
  if (!f)
    return;
  fprintf(f, "%u %u\n", (unsigned)a, slot);
  fclose(f);
}
int main(int argc, char **argv) {
  const char *up = NULL, *down = NULL, *permit = NULL;
  ports p = {.dock={.fd=-1}, .permit_fd = -1, .last_permit = -1, .trace_fd = -1, .previous_trace = -1};
  uint64_t boot = 0;
  for (int i = 1; i + 1 < argc; i += 2) {
    if (!strcmp(argv[i], "--upstream"))
      up = argv[i + 1];
    else if (!strcmp(argv[i], "--aux"))
      down = argv[i + 1];
    else if (!strcmp(argv[i], "--dock-fixture-fds")) {
      if (sscanf(argv[i+1],"%d,%d,%d,%d,%d,%d",&p.dock.fd,&p.dock.xfd,&p.dock.yfd,&p.dock.exfd,&p.dock.eyfd,&p.dock.rails)!=6) return 2;
    }
    else if (!strcmp(argv[i], "--supply-trace-fd")) {
      char *end = NULL;
      long fd = strtol(argv[i + 1], &end, 10);
      if (!end || *end || fd < 0 || fd > INT_MAX) return 2;
      p.trace_fd = (int)fd;
    }
    else if (!strcmp(argv[i], "--sensors"))
      p.sensors = argv[i + 1];
    else if (!strcmp(argv[i], "--motion-sense"))
      p.motion = argv[i + 1];
    else if (!strcmp(argv[i], "--aux-permit"))
      permit = argv[i + 1];
    else if (!strcmp(argv[i], "--actuators"))
      p.actuator = argv[i + 1];
    else {
      fprintf(stderr, "unknown loader option\n");
      return 2;
    }
  }
  if (!up || !down || argc % 2 == 0) {
    fprintf(stderr,
            "loader-emulator --upstream TTY|- --aux TTY [--motion-sense FILE] "
            "[--sensors FILE] [--actuators FILE] [--aux-permit FILE]\n");
    return 2;
  }
  if (permit) {
    p.permit_fd = open(permit, O_WRONLY | O_CREAT | O_CLOEXEC, 0600);
    if (p.permit_fd < 0 || ftruncate(p.permit_fd, 1))
      return 2;
    close_permit_fd = p.permit_fd;
    if (atexit(close_permit))
      return 2;
    publish_permit(&p, false);
    signal(SIGTERM, signal_stop);
    signal(SIGINT, signal_stop);
  }
  int rng = open("/dev/urandom", O_RDONLY);
  if (rng < 0 || read(rng, &boot, sizeof boot) != (ssize_t)sizeof boot || !boot)
    return 2;
  close(rng);
  if (!strcmp(up, "-")) {
    p.input = STDIN_FILENO;
    p.output = STDOUT_FILENO;
  } else {
    p.input = raw_port(up);
    p.output = p.input;
  }
  p.aux = raw_port(down);
  if (p.actuator && (snprintf(p.index_path, sizeof p.index_path, "%s.index",
                              p.actuator) >= (int)sizeof p.index_path ||
                     snprintf(p.index_tmp, sizeof p.index_tmp, "%s.index.tmp",
                              p.actuator) >= (int)sizeof p.index_tmp))
    return 2;
  loader l;
  p.machine = &l;
  loader_init(&l, (loader_io){&p, aux, drive, index_pins}, boot);
  while (!stopping) {
    (void)sample(&p);
    struct pollfd f = {p.input, POLLIN, 0};
    int ready = poll(&f, 1, 2);
    if (ready < 0 && errno == EINTR)
      continue;
    if (ready < 0)
      return 2;
    if (f.revents & POLLIN) {
      uint8_t in[64], out[64];
      ssize_t n = read(p.input, in, sizeof in);
      if (n <= 0)
        return 0;
      uint32_t latest = sample(&p);
      for (ssize_t i = 0; i < n; i++)
        if (loader_receive(&l, in[i], millis(), latest, out)) {
          publish_permit(&p, loader_aux_permitted(&l, sense(&p)));
          if (p.dock.fd>=0 && out[1]=='S') {
            /* Only the native instrument has this fixture extension. A production
             * unmodified TL board sends zero in these reserved response bytes. */
            out[56]=0xD1; out[57]=p.dock.state;
            uint16_t crc=loader_crc(out,62); out[62]=(uint8_t)crc;out[63]=(uint8_t)(crc>>8);
          }
          if (!transfer_fd(p.output, out, 64, true, millis() + 43u, NULL,
                           false))
            return 2;
        }
    } else if (f.revents & (POLLHUP | POLLERR | POLLNVAL))
      return 0;
  }
  return 0;
}
