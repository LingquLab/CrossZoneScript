#define _GNU_SOURCE
#include <signal.h>
#include <fcntl.h>
#include <unistd.h>
#include <errno.h>
static struct sigaction previous;
static int output_fd = -1;
static char *number(char *p, long value) {
    unsigned long v = value < 0 ? (unsigned long)(-(value + 1)) + 1 : (unsigned long)value;
    if (value < 0) *p++ = '-';
    char tmp[32]; int n = 0;
    do { tmp[n++] = '0' + v % 10; v /= 10; } while (v);
    while (n) *p++ = tmp[--n];
    return p;
}
static char *literal(char *p, const char *s) { while (*s) *p++ = *s++; return p; }
static void record_signal(int sig, siginfo_t *info, void *context) {
    const int saved_errno = errno;
    char buf[256], *p = buf;
    p = literal(p, "{\"signal\":"); p = number(p, sig);
    p = literal(p, ",\"receiver_pid\":"); p = number(p, getpid());
    p = literal(p, ",\"sender_pid\":"); p = number(p, info->si_pid);
    p = literal(p, ",\"sender_uid\":"); p = number(p, info->si_uid);
    p = literal(p, ",\"si_code\":"); p = number(p, info->si_code);
    p = literal(p, "}\n");
    if (output_fd >= 0) { ssize_t ignored = write(output_fd, buf, p - buf); (void)ignored; }
    errno = saved_errno;
    if (previous.sa_flags & SA_SIGINFO) previous.sa_sigaction(sig, info, context);
    else if (previous.sa_handler == SIG_DFL) {
        sigaction(sig, &previous, 0);
        raise(sig);
    } else if (previous.sa_handler != SIG_IGN) previous.sa_handler(sig);
}
int configure_signal_log(const char *path) {
    output_fd = open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
    return output_fd < 0 ? -1 : 0;
}
int install_term_logger(void) {
    struct sigaction action;
    if (sigaction(SIGTERM, 0, &action)) return -1;
    if ((action.sa_flags & SA_SIGINFO) && action.sa_sigaction == record_signal) return 0;
    previous = action;
    action.sa_sigaction = record_signal;
    action.sa_flags |= SA_SIGINFO;
    return sigaction(SIGTERM, &action, 0);
}
