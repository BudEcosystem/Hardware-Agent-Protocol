/* Native board fixture: USB on stdin/out, nine independent pod serial file
 * descriptors, an input-contact byte, and an observable one-hot relay selector.
 */
#define _POSIX_C_SOURCE 200809L
#include "hub.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

typedef struct {
  hub h;
  int safety, rails, ext_sense, ports[9], diagnostics, dock;
  bool log_socket;
  struct {
    const char *reason, *device;
    unsigned port;
    size_t received;
    uint32_t started, elapsed;
  } trace;
} fixture;
static uint32_t now_ms(void) {
  struct timespec t;
  if (clock_gettime(CLOCK_MONOTONIC, &t))
    exit(2);
  return (uint32_t)((uint64_t)t.tv_sec * 1000u +
                    (uint64_t)t.tv_nsec / 1000000u);
}
static hub_sample sample(fixture *f) {
  uint8_t inputs = 0;
  if (pread(f->safety, &inputs, 1, 0) != 1)
    inputs = 0;
  uint32_t now=now_ms();
  uint16_t registered=inputs;
  if (f->dock>=0) {
    uint8_t bytes[16]={0};
    uint32_t heartbeat=0;
    bool readable=pread(f->dock,bytes,sizeof(bytes),0)==(ssize_t)sizeof(bytes);
    memcpy(&heartbeat,bytes+12,4);
    bool live=readable && (uint32_t)(now-heartbeat)<80u;
    bool clear=live && bytes[0]==0 && bytes[1]==0 && bytes[8]==1 && bytes[9]==1;
    bool held=live && bytes[0]==1 && bytes[1]==0 && bytes[8]==3 && bytes[9]==2;
    if (!clear) registered|=0x100u; /* Either raw stage relay. */
    if (!clear && !held) registered|=0x200u; /* EXT forced off while transitioning/fault. */
  }
  return (hub_sample){.inputs = registered, .now = now, .connected = true};
}
static void rail(void *ctx, uint8_t active) {
  fixture *f = ctx;
  char ext = active == 9 ? '1' : '0';
  if (pwrite(f->rails, &active, 1, 0) != 1 ||
      pwrite(f->ext_sense, &ext, 1, 0) != 1)
    exit(2);
}
/* The core checks its own reply and applies any rail drop. These labels only
 * describe a failed native PTY transaction, without recording either frame. */
static const char *mismatch(const uint8_t *q, const uint8_t *r, bool loader) {
  uint16_t crc = (uint16_t)((unsigned)r[62] | ((unsigned)r[63] << 8));
  if (hub_crc(r, 62) != crc)
    return "reply-crc";
  if (memcmp(r, loader ? "TS\1" : "TR\1", 3))
    return "header";
  if (r[3] != q[3])
    return "opcode";
  if (memcmp(r + (loader ? 36 : 4), q + (loader ? 16 : 12), 4))
    return "sequence";
  if (memcmp(r + 60, q + 30, 2))
    return "request-tag";
  return NULL;
}
static bool record_failure(fixture *f, const char *reason) {
  f->trace.reason = reason;
  f->trace.elapsed = now_ms() - f->trace.started;
  return false;
}
static void open_diagnostics(fixture *f) {
  struct stat dest;
  f->diagnostics = -1;
  if (fstat(STDERR_FILENO, &dest))
    return;
  if (S_ISREG(dest.st_mode) || S_ISSOCK(dest.st_mode)) {
    f->diagnostics = STDERR_FILENO;
    f->log_socket = S_ISSOCK(dest.st_mode);
  } else {
    /* Separate Linux file description: a full test log pipe cannot block the
     * watchdog loop or change the launching process's stderr flags. */
    f->diagnostics =
        open("/proc/self/fd/2", O_WRONLY | O_NOCTTY | O_NONBLOCK | O_CLOEXEC);
  }
}
static void report_failure(fixture *f) {
  if (f->trace.reason) {
    char line[144];
    int length = snprintf(
        line, sizeof(line),
        "native-hub port=%u device=%s reason=%s rx=%zu/64 elapsed_ms=%u\n",
        f->trace.port, f->trace.device, f->trace.reason, f->trace.received,
        (unsigned)f->trace.elapsed);
    f->trace.reason = NULL;
    if (f->diagnostics >= 0 && length > 0 && (size_t)length < sizeof(line)) {
      if (f->log_socket)
        (void)send(f->diagnostics, line, (size_t)length,
                   MSG_DONTWAIT | MSG_NOSIGNAL);
      else if (write(f->diagnostics, line, (size_t)length) < 0)
        return; /* Drop a diagnostic under backpressure; never retry it. */
    }
  }
}
static bool transfer(void *ctx, uint8_t port, const uint8_t *q, uint8_t *r) {
  fixture *f = ctx;
  int fd = f->ports[port - 1u];
  uint64_t gen = f->h.generation;
  uint32_t start = now_ms();
  bool loader = port == 9 && !memcmp(q, "TL\1", 3);
  f->trace.port = port;
  f->trace.device = loader ? "loader" : "pod";
  f->trace.started = start;
  f->trace.received = 0;
  /* Discard delayed tail from an earlier transaction prior to TX. */
  if (tcflush(fd, TCIFLUSH))
    return record_failure(f, "flush");
  if (write(fd, q, POD_REQUEST_BYTES) != POD_REQUEST_BYTES)
    return record_failure(f, "write");
  while (f->trace.received < 64 && now_ms() - start < 65u) {
    hub_tick(&f->h, sample(f));
    if (f->h.generation != gen)
      return record_failure(f, "interlock-change");
    struct pollfd poller = {.fd = fd, .events = POLLIN};
    int n = poll(&poller, 1, 1);
    if (n < 0 && errno == EINTR)
      continue;
    if (n < 0 || (poller.revents & (POLLHUP | POLLERR | POLLNVAL)))
      return record_failure(f, "poll");
    if (!n)
      continue;
    ssize_t count = read(fd, r + f->trace.received, 64u - f->trace.received);
    if (count <= 0)
      return record_failure(f, "read");
    f->trace.received += (size_t)count;
  }
  if (f->trace.received != 64)
    return record_failure(f, "timeout");
  const char *reason = mismatch(q, r, loader);
  if (reason)
    record_failure(f, reason);
  return true;
}
static int fd_arg(const char *arg) {
  char *end;
  long v = strtol(arg, &end, 10);
  if (!*arg || *end || v < 3 || v > INT_MAX)
    exit(2);
  return (int)v;
}
int main(int argc, char **argv) {
  if (argc != 13 && argc != 14) {
    fputs("usage: hub-emulator safety-fd rails-fd ext-sense-fd port1-fd ... "
          "port9-fd\n",
          stderr);
    return 2;
  }
  fixture f = {.dock = argc==14 ? fd_arg(argv[13]) : -1, .safety = fd_arg(argv[1]),
               .rails = fd_arg(argv[2]),
               .ext_sense = fd_arg(argv[3])};
  signal(SIGPIPE,
         SIG_IGN); /* a closed diagnostics pipe must not kill the hub */
  open_diagnostics(&f);
  for (unsigned i = 0; i < 9; ++i)
    f.ports[i] = fd_arg(argv[4 + i]);
  /* The native process has a distinct boot witness for each fixture lifetime.
   */
  uint64_t nonce = 0;
  FILE *random = fopen("/dev/urandom", "rb");
  if (!random || fread(&nonce, sizeof(nonce), 1, random) != 1)
    return 2;
  fclose(random);
  hub_init(&f.h, (hub_io){&f, rail, transfer}, nonce);
  for (;;) {
    hub_sample s = sample(&f);
    hub_tick(&f.h, s);
    hub_service_loader_stop(&f.h, s.now);
    report_failure(&f);
    struct pollfd p = {.fd = STDIN_FILENO, .events = POLLIN};
    int n = poll(&p, 1, 2);
    if (n < 0 && errno == EINTR)
      continue;
    if (n < 0 || (p.revents & (POLLHUP | POLLERR | POLLNVAL)))
      break;
    if (!n)
      continue;
    uint8_t data[256], out[HUB_TX];
    ssize_t len = read(STDIN_FILENO, data, sizeof data);
    if (len <= 0)
      break;
    for (ssize_t i = 0; i < len; ++i) {
      if (hub_byte(&f.h, data[i], sample(&f), out) &&
          write(STDOUT_FILENO, out, HUB_TX) != HUB_TX) {
        rail(&f, 0);
        return 2;
      }
      report_failure(&f);
    }
  }
  rail(&f, 0);
  return 0;
}
