/* Fixed offline application: gzip, restore, and compare a synthetic access log.
 * Invoked as /archive by the guest's PID 1; no caller-supplied files or options. */
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include <zlib.h>

#define ROWS 16384u
#define ROW_BYTES 128u
#define TOTAL_BYTES (ROWS * ROW_BYTES)
#define WORK "/rocket-archive"
#define ORIGINAL WORK "/access.log"
#define GZIP_FILE WORK "/access.log.gz"
#define RESTORED WORK "/restored.log"

static int generate(void) {
    FILE *out = fopen(ORIGINAL, "wb");
    if (!out) return 0;
    int ok = 1;
    for (unsigned i = 0; i < ROWS; ++i) {
        char line[ROW_BYTES];
        memset(line, ' ', sizeof line);
        int n = snprintf(line, sizeof line,
                         "record=%05u region=%u status=%03u path=/offline/fixture/%03u",
                         i, i % 5, i % 7 ? 200u : 404u, i % 256);
        if (n < 0 || (size_t)n >= sizeof line - 1) { ok = 0; break; }
        line[n] = ' ';
        line[sizeof line - 1] = '\n';
        if (fwrite(line, 1, sizeof line, out) != sizeof line) { ok = 0; break; }
    }
    return fclose(out) == 0 && ok;
}

static int pack(unsigned *packed) {
    FILE *in = fopen(ORIGINAL, "rb");
    if (!in) return 0;
    gzFile out = gzopen(GZIP_FILE, "wb1");
    if (!out) { fclose(in); return 0; }
    unsigned char buf[16384];
    size_t n;
    int ok = 1;
    while ((n = fread(buf, 1, sizeof buf, in))) {
        if (gzwrite(out, buf, (unsigned)n) != (int)n) { ok = 0; break; }
    }
    if (ferror(in)) ok = 0;
    if (fclose(in) != 0) ok = 0;
    if (gzclose(out) != Z_OK) ok = 0;
    struct stat st;
    if (!ok || stat(GZIP_FILE, &st) != 0 || st.st_size <= 0
            || st.st_size >= TOTAL_BYTES) return 0;
    *packed = (unsigned)st.st_size;
    return 1;
}

static int restore(void) {
    gzFile in = gzopen(GZIP_FILE, "rb");
    if (!in) return 0;
    FILE *out = fopen(RESTORED, "wb");
    if (!out) { gzclose(in); return 0; }
    unsigned char buf[16384];
    int n;
    unsigned count = 0;
    while ((n = gzread(in, buf, sizeof buf)) > 0) {
        if ((unsigned)n > TOTAL_BYTES - count
                || fwrite(buf, 1, (size_t)n, out) != (size_t)n) break;
        count += (unsigned)n;
    }
    int ok = n == 0 && count == TOTAL_BYTES && gzeof(in) && !gzdirect(in);
    if (gzclose(in) != Z_OK) ok = 0;
    if (fclose(out) != 0) ok = 0;
    return ok;
}

static int compare(uLong *crc) {
    FILE *a = fopen(ORIGINAL, "rb");
    if (!a) return 0;
    FILE *b = fopen(RESTORED, "rb");
    if (!b) { fclose(a); return 0; }
    unsigned char left[16384], right[16384];
    int ok = 1;
    *crc = crc32(0L, Z_NULL, 0);
    for (unsigned i = 0; i < TOTAL_BYTES; i += sizeof left) {
        if (fread(left, 1, sizeof left, a) != sizeof left
                || fread(right, 1, sizeof right, b) != sizeof right
                || memcmp(left, right, sizeof left)) { ok = 0; break; }
        *crc = crc32(*crc, right, sizeof right);
    }
    if (fgetc(a) != EOF || fgetc(b) != EOF || ferror(a) || ferror(b)) ok = 0;
    if (fclose(a) != 0) ok = 0;
    if (fclose(b) != 0) ok = 0;
    return ok;
}

static int remove_file(const char *name) {
    return unlink(name) == 0 || errno == ENOENT;
}

int main(int argc, char **argv) {
    if (argc != 2 || getppid() != 1 || strlen(argv[1]) != 24
            || strspn(argv[1], "0123456789abcdef") != 24) return 80;
    unsigned packed = 0;
    uLong crc = 0;
    int rc = 0;
    if (mkdir(WORK, 0700) != 0) rc = 81;
    else {
        if (!generate()) rc = 82;
        else if (!pack(&packed)) rc = 83;
        else if (!restore()) rc = 84;
        else if (!compare(&crc) || crc != 0xe7c8e9b5UL) rc = 85;
        int clean = remove_file(ORIGINAL);
        clean &= remove_file(GZIP_FILE);
        clean &= remove_file(RESTORED);
        if (rmdir(WORK) != 0 || !clean) rc = 86;
    }
    if (rc) printf("ROCKET_APP %s archive error=%d\n", argv[1], rc);
    else printf("ROCKET_APP %s archive bytes=%u gzip_bytes=%u crc32=%08lx cleaned=1\n",
                argv[1], TOTAL_BYTES, packed, crc);
    return rc;
}
