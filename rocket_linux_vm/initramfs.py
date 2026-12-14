"""An uncompressed Linux newc archive. Only the locally built test programs."""
import stat

def initramfs(program: bytes, *, archive_app: bytes | None = None) -> bytes:
    out = bytearray()
    def add(i, name, mode, data=b"", major=0, minor=0):
        name = name.encode("ascii") + b"\0"
        fields = (i, mode, 0, 0, 1, 0, len(data), 0, 0, major, minor, len(name), 0)
        out.extend(b"070701" + b"".join(b"%08x" % n for n in fields))
        out.extend(name)
        out.extend(bytes(-len(out) % 4))
        out.extend(data)
        out.extend(bytes(-len(out) % 4))
    add(1, "dev", stat.S_IFDIR | 0o755)
    add(2, "dev/console", stat.S_IFCHR | 0o600, major=5, minor=1)
    add(3, "init", stat.S_IFREG | 0o755, program)
    if archive_app is not None:
        add(4, "archive", stat.S_IFREG | 0o755, archive_app)
    add(4 if archive_app is None else 5, "TRAILER!!!", 0)
    return bytes(out)
