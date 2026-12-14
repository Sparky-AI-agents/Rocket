/* Tiny disposable guest. Only the two built-in test applications can run. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/reboot.h>
#include <sys/sysinfo.h>
#include <sys/utsname.h>
#include <sys/wait.h>

static int application(const char *name, const char *nonce) {
    /* Check a bounded amount of actual writable memory, not just an exit code. */
    size_t n = 8u * 1024u * 1024u;
    volatile unsigned char *m = malloc(n);
    if (!m) return 70;
    for (size_t i = 0; i < n; i += 4096)
        m[i] = (unsigned char)(i / 4096);
    for (size_t i = 0; i < n; i += 4096)
        if (m[i] != (unsigned char)(i / 4096)) return 71;
    free((void *)m);
    printf("ROCKET_APP %s %s pages=2048\n", nonce, name);
    return strcmp(name, "fail") == 0 ? 42 : 0;
}

int main(int argc, char **argv) {
    setbuf(stdout, NULL);
    if (getpid() != 1) {
        if (argc != 3) return 72;
        return application(argv[1], argv[2]);
    }
    struct utsname u;
    struct sysinfo info;
    if (argc != 3 || uname(&u) || sysinfo(&info)) {
        fprintf(stderr, "ROCKET_BOOT_ERROR argc=%d\n", argc);
    } else {
        unsigned long long kib = ((unsigned long long)info.totalram * info.mem_unit) / 1024;
        printf("ROCKET_BOOT %s %s %s %s ram_kib=%llu\n",
               argv[2], u.sysname, u.release, u.machine, kib);
        int status;
        pid_t pid = fork();
        if (pid == 0) {
            if (strcmp(argv[1], "archive") == 0)
                execl("/archive", "rocket-archive", argv[2], (char *)0);
            else
                execl("/init", "rocket-smoke", argv[1], argv[2], (char *)0);
            _exit(73);
        }
        if (pid > 0 && waitpid(pid, &status, 0) == pid && WIFEXITED(status))
            printf("ROCKET_EXIT %s code=%d\n", argv[2], WEXITSTATUS(status));
    }
    reboot(RB_POWER_OFF);
    return 74;
}
