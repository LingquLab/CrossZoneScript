/* Trace signals in one newly created diagnostic process tree; forward them unchanged. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/ptrace.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

static int log_fd = -1;
static pid_t synthetic_stops[4096];
static size_t stop_count;

static char *text(char *p, const char *s) {
    while (*s) *p++ = *s++;
    return p;
}

static char *number(char *p, long n) {
    char digits[32];
    unsigned long value = n < 0 ? (unsigned long)(-n) : (unsigned long)n;
    int count = 0;
    if (n < 0) *p++ = '-';
    do { digits[count++] = (char)('0' + value % 10); value /= 10; } while (value);
    while (count) *p++ = digits[--count];
    return p;
}

static ssize_t process_file(pid_t pid, const char *leaf, char *data, size_t capacity) {
    char path[80];
    char *p = text(path, "/proc/"); p = number(p, pid); *p++ = '/'; p = text(p, leaf); *p = 0;
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    ssize_t length = read(fd, data, capacity); close(fd); return length;
}

static pid_t parent_of(pid_t pid) {
    char status[4096];
    ssize_t length = process_file(pid, "status", status, sizeof(status));
    for (ssize_t i = 0; i + 5 < length; ++i) {
        if ((i == 0 || status[i - 1] == '\n') && status[i] == 'P' && status[i + 1] == 'P' &&
            status[i + 2] == 'i' && status[i + 3] == 'd' && status[i + 4] == ':') {
            i += 5; while (i < length && (status[i] == ' ' || status[i] == '\t')) ++i;
            pid_t value = 0;
            while (i < length && status[i] >= '0' && status[i] <= '9') value = value * 10 + status[i++] - '0';
            return value;
        }
    }
    return 0;
}

static int contains(const char *data, ssize_t length, const char *needle) {
    for (ssize_t i = 0; i < length; ++i) {
        ssize_t j = 0;
        while (needle[j] && i + j < length && data[i + j] == needle[j]) ++j;
        if (!needle[j]) return 1;
    }
    return 0;
}

static char *metadata(char *p, pid_t pid, const char *prefix) {
    char data[4096];
    ssize_t length = process_file(pid, "comm", data, sizeof(data));
    if (length > 0) {
        p = text(p, ",\""); p = text(p, prefix); p = text(p, "_comm\":\"");
        for (ssize_t i = 0; i < length && i < 63 && data[i] != '\n'; ++i) {
            char c = data[i];
            *p++ = ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
                (c >= '0' && c <= '9') || c == '_' || c == '-' || c == '.') ? c : '_';
        }
        *p++ = '"';
    }
    length = process_file(pid, "cmdline", data, sizeof(data));
    if (length <= 0) return p;
    const char *needles[] = {"ython", "torch", "isheng", "runc", "codex-pr3", "recv-v5", "cleanup", "watchdog", "ab491237-747d-4c36-8dbd-ead9213f0d5d"};
    const char *labels[] = {"python_fragment", "torch", "bisheng_fragment", "runc", "task_root_fragment", "recv_v5", "cleanup", "watchdog", "current_session"};
    p = text(p, ",\""); p = text(p, prefix); p = text(p, "_argument_markers\":[");
    int comma = 0;
    for (size_t i = 0; i < sizeof(needles) / sizeof(needles[0]); ++i) {
        if (!contains(data, length, needles[i])) continue;
        if (comma) *p++ = ',';
        *p++ = '"'; p = text(p, labels[i]); *p++ = '"'; comma = 1;
    }
    *p++ = ']';
    p = text(p, ",\""); p = text(p, prefix); p = text(p, "_argument_scan_limited\":");
    p = text(p, length == (ssize_t)sizeof(data) ? "true" : "false");
    return p;
}

/* Only async-signal-safe operations are used here and in the SIGTERM handler. */
static void record(const char *receiver, pid_t target, const siginfo_t *info) {
    char row[2048];
    char *p = text(row, "{\"receiver\":\"");
    p = text(p, receiver); p = text(p, "\",\"target_pid\":"); p = number(p, target);
    p = text(p, ",\"sender_pid\":"); p = number(p, info->si_pid);
    p = text(p, ",\"sender_uid\":"); p = number(p, info->si_uid);
    p = text(p, ",\"signal\":"); p = number(p, info->si_signo);
    p = text(p, ",\"sender_code\":"); p = number(p, info->si_code);
    if (info->si_pid > 0) {
        pid_t parent = parent_of(info->si_pid), grandparent = parent > 0 ? parent_of(parent) : 0;
        p = text(p, ",\"sender_ppid\":"); p = number(p, parent);
        p = metadata(p, info->si_pid, "sender");
        if (parent > 0) p = metadata(p, parent, "parent");
        p = text(p, ",\"sender_grandparent_pid\":"); p = number(p, grandparent);
        if (grandparent > 0) p = metadata(p, grandparent, "grandparent");
    }
    p = text(p, "}\n");
    ssize_t ignored = write(log_fd, row, (size_t)(p - row));
    (void)ignored;
}

static void terminate(int signo, siginfo_t *info, void *context) {
    (void)context;
    record("tracer", getpid(), info);
    /* SA_RESETHAND already restored the default; deliver the original termination. */
    kill(getpid(), signo);
}

static int consume_stop(pid_t pid) {
    for (size_t i = 0; i < stop_count; ++i) {
        if (synthetic_stops[i] == pid) {
            synthetic_stops[i] = synthetic_stops[--stop_count];
            return 1;
        }
    }
    return 0;
}

int main(int argc, char **argv) {
    if (argc < 4) return 125;
    log_fd = open(argv[1], O_WRONLY | O_CREAT | O_EXCL | O_APPEND | O_CLOEXEC, 0600);
    if (log_fd < 0) { perror("signal log"); return 125; }
    struct sigaction action = {0};
    action.sa_sigaction = terminate;
    action.sa_flags = SA_SIGINFO | SA_RESETHAND;
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGTERM, &action, NULL) < 0) return 125;
    pid_t child = fork();
    if (child < 0) return 125;
    if (child == 0) {
        if (ptrace(PTRACE_TRACEME, 0, NULL, NULL) < 0) _exit(125);
        raise(SIGSTOP);
        execvp(argv[2], argv + 2);
        _exit(127);
    }
    int status;
    if (waitpid(child, &status, 0) != child || !WIFSTOPPED(status)) return 125;
    unsigned long options = PTRACE_O_TRACEFORK | PTRACE_O_TRACEVFORK | PTRACE_O_TRACECLONE |
        PTRACE_O_TRACEEXEC | PTRACE_O_EXITKILL;
    if (ptrace(PTRACE_SETOPTIONS, child, NULL, options) < 0) { perror("ptrace options"); return 125; }
    if (ptrace(PTRACE_CONT, child, NULL, NULL) < 0) return 125;
    int child_code = 125;
    for (;;) {
        pid_t pid = waitpid(-1, &status, __WALL);
        if (pid < 0) {
            if (errno == EINTR) continue;
            if (errno == ECHILD) break;
            return 125;
        }
        if (WIFEXITED(status) || WIFSIGNALED(status)) {
            if (pid == child) child_code = WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
            continue;
        }
        if (!WIFSTOPPED(status)) continue;
        int signo = WSTOPSIG(status);
        unsigned event = (unsigned)status >> 16;
        if (signo == SIGTRAP && event) {
            if (event == PTRACE_EVENT_FORK || event == PTRACE_EVENT_VFORK || event == PTRACE_EVENT_CLONE) {
                unsigned long new_pid = 0;
                if (ptrace(PTRACE_GETEVENTMSG, pid, NULL, &new_pid) == 0 && stop_count < 4096)
                    synthetic_stops[stop_count++] = (pid_t)new_pid;
            }
            signo = 0;
        } else if (signo == SIGSTOP && consume_stop(pid)) {
            signo = 0;
        } else if (signo == SIGTERM) {
            siginfo_t info;
            if (ptrace(PTRACE_GETSIGINFO, pid, NULL, &info) == 0) record("child", pid, &info);
        }
        if (ptrace(PTRACE_CONT, pid, NULL, signo) < 0 && errno != ESRCH) return 125;
    }
    return child_code;
}
