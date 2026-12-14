#!/bin/sh
# Build the reviewed fixture only. No dependency fetch or automatic execution.
set -eu
umask 077
if [ "$#" -ne 1 ] || [ ! -d "$1" ]; then
    echo "usage: sh tools/wine/build_fixture.sh EXISTING_OUTPUT_DIRECTORY" >&2
    exit 2
fi
source_dir="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
out="$(CDPATH='' cd -- "$1" && pwd)/WindowProbe.exe"
build="$(mktemp -d /tmp/rocket-probe.XXXXXXXX)"
trap 'rm -f "$build"/WindowProbe.exe "$build"/WindowProbe.o "$build"/user32.def "$build"/kernel32.def "$build"/user32.lib "$build"/kernel32.lib; rmdir "$build"' EXIT
src="$source_dir/WindowProbe.c"
cd "$build"
if command -v x86_64-w64-mingw32-gcc >/dev/null 2>&1; then
    x86_64-w64-mingw32-gcc -std=c11 -Wall -Wextra -Werror -Os -mwindows -ffreestanding \
        -nostdlib -Wl,--entry,entry,--no-insert-timestamp "$src" -o WindowProbe.exe -luser32 -lkernel32
elif [ "$(uname -m)" = x86_64 ] && command -v lld-link >/dev/null 2>&1; then
    # GNU ld's i386pep output plus LLVM's import library generator. The x64
    # Microsoft ABI is essential; normal Linux x64 calls are not compatible.
    cat > user32.def <<'DEFS'
LIBRARY USER32.dll
EXPORTS
 CreateWindowExA
 ShowWindow
 UpdateWindow
 IsWindowVisible
 GetWindowRect
 GetSystemMetrics
 DestroyWindow
 IsWindow
DEFS
    cat > kernel32.def <<'DEFS'
LIBRARY KERNEL32.dll
EXPORTS
 GetModuleHandleA
 GetEnvironmentVariableA
 CreateFileA
 WriteFile
 CloseHandle
 Sleep
 ExitProcess
DEFS
    lld-link /lib /def:kernel32.def /machine:x64 /out:kernel32.lib
    lld-link /lib /def:user32.def /machine:x64 /out:user32.lib
    gcc -std=c11 -Wall -Wextra -Werror -Os -mabi=ms -mno-red-zone -ffreestanding \
        -fno-asynchronous-unwind-tables -fno-stack-protector -fpie -fno-ident -c "$src" -o WindowProbe.o
    ld -mi386pep --subsystem windows --no-insert-timestamp -e entry \
        -o WindowProbe.exe WindowProbe.o user32.lib kernel32.lib
else
    echo 'Requires x86_64-w64-mingw32-gcc or x86_64 GCC, GNU PE linker and lld-link.' >&2
    exit 2
fi
# O_EXCL semantics: leave an existing file, directory or symlink alone.
python3 -I -S -B - "$out" <<'PY'
import hashlib
from pathlib import Path
import sys
data = Path("WindowProbe.exe").read_bytes()
with Path(sys.argv[1]).open("xb") as fp:
    fp.write(data)
print(hashlib.sha256(data).hexdigest())
PY
