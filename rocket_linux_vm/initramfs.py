"""An uncompressed Linux newc archive. No host files except the built fixture."""
import stat

def initramfs(program: bytes) -> bytes:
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
    add(4, "TRAILER!!!", 0)
    return bytes(out)
