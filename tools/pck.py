"""Minimal reader for Godot 4 .pck files (unencrypted): list and read files."""
import struct


class Pck:
    def __init__(self, path):
        self.f = open(path, "rb")
        magic, ver, *_ = struct.unpack("<4s4I", self.f.read(20))
        if magic != b"GDPC":
            raise ValueError("not a Godot pck")
        flags, self.base = struct.unpack("<IQ", self.f.read(12))
        if flags & 1:
            raise ValueError("pck directory is encrypted")
        rel = bool(flags & 2)
        if ver >= 3:
            self.f.seek(struct.unpack("<Q", self.f.read(8))[0])
        else:
            self.f.read(64)
        n, = struct.unpack("<I", self.f.read(4))
        self.files = {}
        for _ in range(n):
            l, = struct.unpack("<I", self.f.read(4))
            p = self.f.read(l).rstrip(b"\0").decode("utf-8", "replace")
            off, size = struct.unpack("<QQ", self.f.read(16))
            self.f.read(16)
            fl = struct.unpack("<I", self.f.read(4))[0] if ver >= 2 else 0
            self.files[p.removeprefix("res://")] = (off + (self.base if rel else 0), size, fl)

    def read(self, path):
        off, size, fl = self.files[path]
        if fl & 1:
            raise ValueError(f"{path} is encrypted")
        self.f.seek(off)
        return self.f.read(size)
