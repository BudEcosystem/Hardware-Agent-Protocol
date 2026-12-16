/* Production maps only to V4L2 on a character-device fd. Unit tests link their
 * own backend at build time; no command-line or environment switch exists. */
#ifndef TRIACT_UVC_IO
#define TRIACT_UVC_IO
#include <errno.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#ifdef TRIACT_UVC_TEST
#define BACKEND "native-test-double"
int video_fd(int fd);
int video_ioctl(int fd, unsigned long request, void *arg);
int video_poll(struct pollfd *p, int timeout);
void *video_map(int fd, size_t length, off_t offset);
int video_unmap(void *p, size_t length);
#else
#define BACKEND "linux-v4l2"
static inline int video_fd(int fd) {
  struct stat s;
  return fstat(fd, &s) == 0 && S_ISCHR(s.st_mode);
}
static inline int video_ioctl(int fd, unsigned long r, void *arg) {
  return ioctl(fd, r, arg);
}
static inline int video_poll(struct pollfd *p, int ms) {
  return poll(p, 1, ms);
}
static inline void *video_map(int fd, size_t len, off_t offset) {
  return mmap(NULL, len, PROT_READ | PROT_WRITE, MAP_SHARED, fd, offset);
}
static inline int video_unmap(void *p, size_t n) { return munmap(p, n); }
#endif
#endif
