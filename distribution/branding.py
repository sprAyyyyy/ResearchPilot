"""Draw the workbench's three-layer mark into PNG-backed ICO and ICNS."""
import struct
import zlib


def png(n: int) -> bytes:
    def chunk(tag, content):
        return (struct.pack(">I", len(content)) + tag + content
                + struct.pack(">I", zlib.crc32(tag + content)))

    raw = bytearray()
    for y in range(n):
        raw.append(0)
        v = 36 * (y + 0.5) / n
        for x in range(n):
            u = abs(36 * (x+0.5) / n - 18)
            if max(0, u-8)**2 + max(0, abs(v-18)-8)**2 > 9**2:
                raw.extend((0, 0, 0, 0))
            elif u < 11.1 and (abs(v-11) < 5-u*0.45 or
                               min(abs(v-22+u*0.45), abs(v-28+u*0.45)) < 1.34):
                raw.extend((255, 255, 255, 255))
            else:
                raw.extend((48, 88, 203, 255))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def icons():
    data = {n: png(n) for n in (16, 32, 64, 128, 256, 512)}
    offset = 6 + 16*5
    ico = struct.pack("<HHH", 0, 1, 5)
    for n in (16, 32, 64, 128, 256):
        ico += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(data[n]), offset)
        offset += len(data[n])
    ico += b"".join(data[n] for n in (16, 32, 64, 128, 256))
    mac = b"".join(tag+struct.pack(">I", 8+len(data[n]))+data[n]
                   for n, tag in zip(data, (b"icp4", b"icp5", b"icp6", b"ic07", b"ic08", b"ic09"), strict=True))
    return ico, b"icns"+struct.pack(">I", len(mac)+8)+mac
