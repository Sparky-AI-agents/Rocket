/*
 * Tiny x64 Win32 app, linked only with User32 and Kernel32. No CRT, SDK
 * headers or extra DLLs. Build for the Windows x64 ABI, not Linux SysV.
 * Each receipt is an observation by this fixture, not a screenshot.
 */
#if !defined(__x86_64__)
#error This fixture is for x64 only
#endif
typedef unsigned int DWORD;
typedef void *HANDLE;
typedef struct { int left, top, right, bottom; } RECT;

extern HANDLE CreateWindowExA(DWORD, const char *, const char *, DWORD,
                               int, int, int, int, HANDLE, HANDLE, HANDLE, void *);
extern int ShowWindow(HANDLE, int);
extern int UpdateWindow(HANDLE);
extern int IsWindowVisible(HANDLE);
extern int GetWindowRect(HANDLE, RECT *);
extern int GetSystemMetrics(int);
extern int DestroyWindow(HANDLE);
extern int IsWindow(HANDLE);
extern HANDLE GetModuleHandleA(const char *);
extern DWORD GetEnvironmentVariableA(const char *, char *, DWORD);
extern HANDLE CreateFileA(const char *, DWORD, DWORD, void *, DWORD, DWORD, HANDLE);
extern int WriteFile(HANDLE, const void *, DWORD, DWORD *, void *);
extern int CloseHandle(HANDLE);
extern void Sleep(DWORD);
extern __attribute__((noreturn)) void ExitProcess(DWORD);

static int record(HANDLE file, const char *text, DWORD length) {
    DWORD written = 0;
    return WriteFile(file, text, length, &written, 0) && written == length;
}

void entry(void) {
    char token[25];
    if (GetEnvironmentVariableA("ROCKET_PROBE_TOKEN", token, sizeof token) != 24)
        ExitProcess(10);
    for (unsigned i = 0; i < 24; ++i) {
        if (!(('0' <= token[i] && token[i] <= '9') || ('a' <= token[i] && token[i] <= 'f')))
            ExitProcess(11);
    }

    /* A top-level STATIC control handles painting and lifetime itself. */
    const DWORD caption = 0x00c00000, center = 0x00000201;
    HANDLE window = CreateWindowExA(0, "STATIC", "Rocket | Win32 window test",
        caption | center, 120, 100, 480, 180, 0, 0, GetModuleHandleA(0), 0);
    if (!window) ExitProcess(12);
    ShowWindow(window, 5); /* SW_SHOW */
    RECT bounds;
    if (!UpdateWindow(window) || !IsWindowVisible(window) || !GetWindowRect(window, &bounds)
            || bounds.left < 0 || bounds.right > GetSystemMetrics(0)
            || bounds.top < 0 || bounds.bottom > GetSystemMetrics(1)
            || bounds.right <= bounds.left || bounds.bottom <= bounds.top)
        ExitProcess(13);

    /* CREATE_NEW prevents overwriting anything on an accidental re-run. */
    HANDLE file = CreateFileA("C:\\rocket-window-proof.txt", 0x40000000,
        0, 0, 1, 0x80, 0);
    if (file == (HANDLE)-1 || !record(file, token, 24) || !record(file, "\nvisible\n", 9))
        ExitProcess(14);
    Sleep(350);
    if (!IsWindowVisible(window) || !DestroyWindow(window) || IsWindow(window))
        ExitProcess(15);
    if (!record(file, "closed\n", 7) || !CloseHandle(file))
        ExitProcess(16);
    ExitProcess(0);
}
