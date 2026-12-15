// Record SIGTERM provenance for this worker, then preserve its previous action.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdint.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

static int record_fd = -1;
static struct sigaction previous;
static char* label(char* out, const char* text) {
    while (*text) *out++ = *text++;
    return out;
}
static char* number(char* out, int64_t value) {
    uint64_t u;
    if (value < 0) { *out++ = '-'; u = (uint64_t)(-(value + 1)) + 1; }
    else u = (uint64_t)value;
    char digits[24]; int count = 0;
    do { digits[count++] = '0' + u % 10; u /= 10; } while (u);
    while (count) *out++ = digits[--count];
    return out;
}
static void observe(int sig, siginfo_t* info, void* context) {
    const int saved_errno = errno;
    char record[256]; char* out = record;
    struct timespec now = {0};
    clock_gettime(CLOCK_REALTIME, &now);
    out = number(label(out, "signal="), sig);
    out = number(label(out, " receiver_pid="), getpid());
    out = number(label(out, " sender_pid="), info->si_pid);
    out = number(label(out, " sender_uid="), info->si_uid);
    out = number(label(out, " code="), info->si_code);
    out = number(label(out, " seconds="), now.tv_sec);
    out = number(label(out, " nanoseconds="), now.tv_nsec);
    *out++ = '\n';
    if (record_fd >= 0) {
        const ssize_t written = write(record_fd, record, out - record);
        (void)written;
    }
    errno = saved_errno;
    if (previous.sa_handler == SIG_IGN) return;
    if (previous.sa_handler == SIG_DFL) {
        sigaction(sig, &previous, 0);
        (void)syscall(SYS_tgkill, getpid(), syscall(SYS_gettid), sig);
        return;
    }
    if (previous.sa_flags & SA_SIGINFO) previous.sa_sigaction(sig, info, context);
    else previous.sa_handler(sig);
}
int ep16_observe_sigterm(const char* path) {
    struct sigaction current;
    if (sigaction(SIGTERM, 0, &current)) return -1;
    if ((current.sa_flags & SA_SIGINFO) && current.sa_sigaction == observe) return 0;
    if (record_fd < 0) record_fd = open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
    if (record_fd < 0) return -2;
    struct sigaction action = {0};
    action.sa_sigaction = observe;
    action.sa_flags = SA_SIGINFO | (current.sa_flags & (SA_RESTART | SA_ONSTACK));
    action.sa_mask = current.sa_mask;
    previous = current;
    return sigaction(SIGTERM, &action, 0);
}
