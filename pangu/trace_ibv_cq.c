/* 测试进程私有的 CQ 调用记录层：原样转发参数及返回值，保留 errno，不替换 provider。 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <link.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <unistd.h>

#ifndef TRACE_DIR
#error "TRACE_DIR must name the experiment directory"
#endif

typedef void *(*create_cq_fn)(void *, int, void *, void *, int);
static create_cq_fn original;
typedef int *(*errno_fn)(void);
static errno_fn application_errno;

void *ibv_create_cq(void *, int, void *, void *, int);

unsigned int la_version(unsigned int version) { (void)version; return LAV_CURRENT; }

unsigned int la_objopen(struct link_map *map, Lmid_t namespace_id, uintptr_t *cookie) {
    (void)map; (void)namespace_id; (void)cookie;
    return LA_FLG_BINDTO | LA_FLG_BINDFROM;
}

uintptr_t la_symbind64(Elf64_Sym *symbol, unsigned int index, uintptr_t *reference,
                     uintptr_t *definition, unsigned int *flags, const char *name) {
    (void)index; (void)reference; (void)definition; (void)flags;
    if (strcmp(name, "__errno_location") == 0) application_errno = (errno_fn)symbol->st_value;
    if (strcmp(name, "ibv_create_cq") == 0) {
        original = (create_cq_fn)symbol->st_value;
        return (uintptr_t)&ibv_create_cq;
    }
    return symbol->st_value;
}

static long pinned_kib(void) {
    FILE *file = fopen("/proc/self/status", "r");
    if (!file) return -1;
    char line[256];
    long value = -1;
    while (fgets(line, sizeof(line), file)) {
        if (sscanf(line, "VmPin: %ld kB", &value) == 1) break;
    }
    fclose(file);
    return value;
}

static void append(const char *text) {
    char path[1024];
    int n = snprintf(path, sizeof(path), "%s/verbs-trace-%ld.jsonl", TRACE_DIR, (long)getpid());
    if (n < 0 || (size_t)n >= sizeof(path)) return;
    int fd = open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
    if (fd >= 0) {
        ssize_t written = write(fd, text, strlen(text));
        (void)written;
        close(fd);
    }
}

__attribute__((constructor)) static void loaded(void) {
    int saved = errno;
    append("{\"event\":\"trace_loaded\",\"method\":\"glibc_audit\"}\n");
    errno = saved;
}

void *ibv_create_cq(void *context, int cqe, void *cq_context, void *channel, int vector) {
    int entering_errno = application_errno ? *application_errno() : 0;
    struct rlimit limit = {0, 0};
    (void)getrlimit(RLIMIT_MEMLOCK, &limit);
    long before = pinned_kib();
    if (application_errno) *application_errno() = entering_errno;
    void *cq;
    if (original) cq = original(context, cqe, cq_context, channel, vector);
    else { if (application_errno) *application_errno() = ENOSYS; cq = NULL; }
    int result_errno = application_errno ? *application_errno() : -1;
    long after = pinned_kib();
    char line[768];
    snprintf(line, sizeof(line),
        "{\"event\":\"ibv_create_cq\",\"cqe\":%d,\"with_channel\":%s,\"vector\":%d,"
        "\"forwarded\":%s,\"created\":%s,\"errno\":%d,\"errno_known\":%s,\"pin_before_kib\":%ld,"
        "\"pin_after_kib\":%ld,\"memlock_soft\":%llu,\"memlock_hard\":%llu}\n",
        cqe, channel ? "true" : "false", vector, original ? "true" : "false", cq ? "true" : "false",
        cq ? 0 : result_errno, application_errno ? "true" : "false", before, after, (unsigned long long)limit.rlim_cur,
        (unsigned long long)limit.rlim_max);
    append(line);
    if (application_errno) *application_errno() = result_errno;
    return cq;
}
