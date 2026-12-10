"""Synthetic display metadata for a 1080p display with a 720p fallback."""

from edid import MAGIC


def descriptor(clock, width, height, hblank, vblank):
    data = bytearray(18)
    data[:2] = (clock // 10).to_bytes(2, 'little')
    data[2:8] = bytes((width % 256, hblank % 256, (width >> 8) * 16 + (hblank >> 8),
                      height % 256, vblank % 256, (height >> 8) * 16 + (vblank >> 8)))
    data[8:12] = bytes((40, 32, 0x55, 0))
    data[17] = 0x1e
    return data


def seal(data):
    data[-1] = -sum(data[:-1]) % 256
    return bytes(data)


def fixture():
    base = bytearray(128)
    base[:8] = MAGIC
    base[8:10] = bytes.fromhex('4c2d')
    base[16:20] = b'\x01\x20\x01\x04'
    base[20:25] = bytes((0x80, 48, 27, 120, 2))
    base[38:54] = b'\x01\x01' * 8
    base[54:72] = descriptor(148500, 1920, 1080, 280, 45)
    base[72:126] = (b'\0\0\0\x10' + b'\0' * 14) * 3
    base[126] = 1
    cta = bytearray(128)
    cta[:4] = bytes((2, 3, 4, 0))
    cta[4:22] = descriptor(74250, 1280, 720, 370, 30)
    return seal(base) + seal(cta)
