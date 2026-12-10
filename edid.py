"""Progressive detailed display timings from checked EDID blocks."""

from dataclasses import dataclass
from fractions import Fraction

BLOCK = 128
MAGIC = bytes.fromhex('00ffffffffffff00')


class EdidError(ValueError):
    pass


@dataclass(frozen=True)
class Timing:
    width: int
    height: int
    horizontal_total: int
    vertical_total: int
    clock_khz: int
    preferred: bool

    @property
    def hz(self):
        return Fraction(self.clock_khz * 1000, self.horizontal_total * self.vertical_total)


def timing(data, preferred=False):
    clock = int.from_bytes(data[:2], 'little') * 10
    if not clock or data[17] & 128:
        return None
    width = (data[4] & 240) * 16 + data[2]
    hblank = (data[4] & 15) * 256 + data[3]
    height = (data[7] & 240) * 16 + data[5]
    vblank = (data[7] & 15) * 256 + data[6]
    if min(width, height, hblank, vblank) == 0:
        raise EdidError('zero active area or blanking in detailed timing')
    return Timing(width, height, width + hblank, height + vblank, clock, preferred)


def timings(data):
    if len(data) < BLOCK or data[:8] != MAGIC or data[18:20] != b'\x01\x04':
        raise EdidError('expected EDID 1.4 base block')
    if data[126] > 8 or len(data) != BLOCK * (1 + data[126]):
        raise EdidError('incorrect or excessive extension count')
    blocks = [data[i:i + BLOCK] for i in range(0, len(data), BLOCK)]
    if any(sum(block) % 256 for block in blocks):
        raise EdidError('EDID checksum mismatch')
    result = [timing(data[start:start + 18], start == 54 and bool(data[24] & 2))
              for start in range(54, 126, 18)]
    for block in blocks[1:]:
        if block[0] != 2 or block[1] != 3:
            continue
        start = block[2]
        if start == 0:
            if any(block[4:127]):
                raise EdidError('CTA payload with no declared offset')
            continue
        if not 4 <= start <= 127:
            raise EdidError('invalid CTA detailed timing offset')
        pos = 4
        while pos < start:
            pos += 1 + (block[pos] & 31)
        if pos != start:
            raise EdidError('CTA data block exceeds collection')
        for pos in range(start, 110, 18):
            result.append(timing(block[pos:pos + 18]))
        if any(block[start + ((127 - start) // 18) * 18:127]):
            raise EdidError('nonzero CTA trailing padding')
    return tuple(mode for mode in result if mode is not None)


def choose(modes, max_clock_khz, min_hz=60):
    allowed = (mode for mode in modes if mode.clock_khz <= max_clock_khz and mode.hz >= min_hz)
    return max(allowed, key=lambda m: (m.preferred, m.width * m.height, m.hz, -m.clock_khz), default=None)
