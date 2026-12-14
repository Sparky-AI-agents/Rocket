/* Guest PID 1 for one operator-trusted static executable. No shell or user argv.
 * Only PID 1 owns the console; app output is data, not the result protocol. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/reboot.h>
#include <sys/resource.h>
#include <sys/sysinfo.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <unistd.h>

enum { LIMIT = 4096 };

static void child(int output, int error) {
    char *const argv[] = {"/app", NULL};
    char *const env[] = {"LANG=C", "TMPDIR=/tmp", NULL};
    struct rlimit no_core = {0, 0};
    char stage = 's';
    int in = open("/dev/null", O_RDONLY | O_CLOEXEC);
    if (in >= 0 && dup2(in, 0) == 0 && dup2(output, 1) == 1 && dup2(output, 2) == 2 &&
        !setrlimit(RLIMIT_CORE, &no_core) && !prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) &&
        !setgroups(0, NULL) && !setgid(65534) && !setuid(65534) && !chdir("/tmp")) {
        stage = 'e';
        execve(argv[0], argv, env);
    }
    /* Successful exec closes this pipe automatically. Do not reserve an app
     * exit code for setup failure: even exit 127 is a legitimate test result. */
    while (write(error, &stage, 1) < 0 && errno == EINTR) {}
    _exit(127);
}

static ssize_t receive(int fd, void *buf, size_t size) {
    ssize_t n;
    do { n = read(fd, buf, size); } while (n < 0 && errno == EINTR);
    return n;
}

static void run(const char *nonce) {
    int output[2], error[2], status;
    if (pipe2(output, O_CLOEXEC) || pipe2(error, O_CLOEXEC)) return;
    pid_t pid = fork();
    if (pid < 0) return;
    if (pid == 0) {
        close(output[0]);
        close(error[0]);
        child(output[1], error[1]);
    }
    close(output[1]);
    close(error[1]);
    char stage = 0;
    if (receive(error[0], &stage, 1) < 0) return;
    close(error[0]);
    unsigned char data[LIMIT + 1];
    size_t size = 0;
    while (size < sizeof(data)) {
        ssize_t n = receive(output[0], data + size, sizeof(data) - size);
        if (n < 0) return;
        if (n == 0) break;
        size += (size_t)n;
    }
    close(output[0]);
    if (size > LIMIT) kill(pid, SIGKILL);
    if (waitpid(pid, &status, 0) != pid) return;

    static const char digits[] = "0123456789abcdef";
    char encoded[2 * LIMIT + 1];
    size_t count = size > LIMIT ? LIMIT : size;
    for (size_t i = 0; i < count; ++i) {
        encoded[2*i] = digits[data[i] >> 4];
        encoded[2*i+1] = digits[data[i] & 15];
    }
    encoded[count * 2] = 0;
    printf("ROCKET_OUTPUT %s hex=%s\n", nonce, encoded);
    if (stage) {
        printf("ROCKET_RESULT %s %s=1\n", nonce, stage == 'e' ? "exec_error" : "setup_error");
    } else if (size > LIMIT) {
        printf("ROCKET_RESULT %s overflow=1\n", nonce);
    } else if (WIFEXITED(status)) {
        printf("ROCKET_RESULT %s exit=%d\n", nonce, WEXITSTATUS(status));
    } else if (WIFSIGNALED(status)) {
        printf("ROCKET_RESULT %s signal=%d\n", nonce, WTERMSIG(status));
    }
}

int main(int argc, char **argv) {
    if (getpid() != 1) return 1;
    struct utsname u;
    struct sysinfo info;
    setbuf(stdout, NULL);
    if (argc == 3 && !strcmp(argv[1], "trusted") && !uname(&u) && !sysinfo(&info)) {
        unsigned long long kib = ((unsigned long long)info.totalram * info.mem_unit) / 1024;
        printf("ROCKET_BOOT %s %s %s %s ram_kib=%llu\n",
               argv[2], u.sysname, u.release, u.machine, kib);
        run(argv[2]);
    }
    reboot(RB_POWER_OFF);
    return 1;
}
