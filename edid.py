"""Progressive detailed display timings from checked EDID blocks."""

import threading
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


def _entries(data):
    """Yield ``(Timing, raw_18_byte_descriptor)`` for every detailed timing."""
    if len(data) < BLOCK or data[:8] != MAGIC or data[18:20] != b'\x01\x04':
        raise EdidError('expected EDID 1.4 base block')
    if data[126] > 8 or len(data) != BLOCK * (1 + data[126]):
        raise EdidError('incorrect or excessive extension count')
    blocks = [data[i:i + BLOCK] for i in range(0, len(data), BLOCK)]
    if any(sum(block) % 256 for block in blocks):
        raise EdidError('EDID checksum mismatch')
    entries = []
    for start in range(54, 126, 18):
        raw = bytes(data[start:start + 18])
        mode = timing(raw, start == 54 and bool(data[24] & 2))
        if mode is not None:
            entries.append((mode, raw))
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
            raw = bytes(block[pos:pos + 18])
            mode = timing(raw)
            if mode is not None:
                entries.append((mode, raw))
        if any(block[start + ((127 - start) // 18) * 18:127]):
            raise EdidError('nonzero CTA trailing padding')
    return entries


def timings(data):
    return tuple(mode for mode, _raw in _entries(data))


def choose(modes, max_clock_khz, min_hz=60):
    allowed = (mode for mode in modes if mode.clock_khz <= max_clock_khz and mode.hz >= min_hz)
    return max(allowed, key=lambda m: (m.preferred, m.width * m.height, m.hz, -m.clock_khz), default=None)


# ---------------------------------------------------------------------------
# Profile board: publish the intersection of two sink EDIDs onto a paged medium
# ---------------------------------------------------------------------------

_PAGE_COUNT = 20
_HEADER_PAGE = 0
_TRAILER_PAGE = 19
_SLOT_PAGES = {1: range(1, 10), 2: range(10, 19)}
_SLOT_SIZE = 9 * BLOCK
_BOARD_MAGIC = b'EP01'
_LAYOUT_VERSION = 1
_DUMMY_DESCRIPTOR = b'\x00\x00\x00\x10' + b'\x00' * 14


def _encode_descriptor(mode):
    data = bytearray(18)
    data[:2] = (mode.clock_khz // 10).to_bytes(2, 'little')
    hblank = mode.horizontal_total - mode.width
    vblank = mode.vertical_total - mode.height
    data[2:8] = bytes((mode.width % 256, hblank % 256,
                       (mode.width >> 8) * 16 + (hblank >> 8),
                       mode.height % 256, vblank % 256,
                       (mode.height >> 8) * 16 + (vblank >> 8)))
    data[8:12] = bytes((40, 32, 0x55, 0))
    data[17] = 0x1e
    return bytes(data)


def _seal(block):
    block = bytearray(block)
    block[-1] = -sum(block[:-1]) % 256
    return bytes(block)


def _mode_key(mode):
    return (mode.width, mode.height, mode.horizontal_total,
            mode.vertical_total, mode.clock_khz)


def _select_preferred(common_modes, first_preferred):
    """The first sink's preferred mode wins while still eligible."""
    if first_preferred is not None:
        preferred_key = _mode_key(first_preferred)
        for mode in common_modes:
            if _mode_key(mode) == preferred_key:
                return mode
    return max(common_modes,
               key=lambda m: (m.width * m.height, m.hz, -m.clock_khz,
                              -m.horizontal_total, -m.vertical_total))


def _build_publication(first, common_modes):
    """Build a sealed EDID carrying exactly the given common modes."""
    preferred = _select_preferred(
        common_modes,
        next((mode for mode, _raw in _entries(first) if mode.preferred), None))
    ordered = sorted(common_modes, key=lambda mode: mode != preferred)

    count = len(ordered)
    if count > 4 + 8 * 6:
        raise EdidError('no common timing')
    cta_blocks = (max(0, count - 4) + 5) // 6

    base = bytearray(BLOCK)
    base[:8] = MAGIC
    base[8:10] = first[8:10]
    base[16:20] = first[16:20]
    base[24] = first[24] | 2
    for slot in range(4):
        start = 54 + 18 * slot
        base[start:start + 18] = (_encode_descriptor(ordered[slot])
                                   if slot < count else _DUMMY_DESCRIPTOR)
    base[126] = cta_blocks
    blob = _seal(base)

    index = 4
    for _ in range(cta_blocks):
        cta = bytearray(BLOCK)
        cta[0], cta[1], cta[2] = 2, 3, 4
        for slot in range(6):
            if index < count:
                start = 4 + 18 * slot
                cta[start:start + 18] = _encode_descriptor(ordered[index])
                index += 1
        blob += _seal(cta)

    published = timings(blob)
    if (len(published) != count or sum(mode.preferred for mode in published) != 1
            or _mode_key(published[0]) != _mode_key(preferred)
            or {_mode_key(m) for m in published}
               != {_mode_key(m) for m in ordered}):
        raise EdidError('failed to build publication')
    return blob


def _record(slot, generation, length, checksum):
    rec = bytearray(64)
    rec[0] = slot
    rec[1:5] = generation.to_bytes(4, 'little')
    rec[5:7] = length.to_bytes(2, 'little')
    rec[7] = length // BLOCK
    rec[8] = checksum
    rec[63] = -sum(rec[:63]) % 256
    return bytes(rec)


class ProfileBoard:
    """Atomic, power-loss tolerant EDID publication over a 20-page medium."""

    def __init__(self, medium):
        self._medium = medium
        self._publish_lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._cached = None

    # -- reading -----------------------------------------------------------

    def current(self):
        with self._cache_lock:
            if self._cached is not None:
                return self._cached
        blob = self._recover()
        with self._cache_lock:
            if self._cached is None:
                self._cached = blob
            return self._cached

    def _read_all_pages(self):
        pages = []
        for index in range(_PAGE_COUNT):
            page = self._medium.read_page(index)
            if not isinstance(page, (bytes, bytearray)) or len(page) != BLOCK:
                raise EdidError('medium page has unexpected size')
            pages.append(bytes(page))
        return pages

    def _load_state(self, pages):
        """Return (header_slot, records, slots) from whatever pages survive."""
        header_slot = 0
        header = pages[_HEADER_PAGE]
        if (header[:4] == _BOARD_MAGIC and header[4] == _LAYOUT_VERSION
                and header[5] in (0, 1, 2) and sum(header) % 256 == 0
                and not any(header[10:127])):
            header_slot = header[5]

        records = {}
        trailer = pages[_TRAILER_PAGE]
        for slot, offset in ((1, 0), (2, 64)):
            rec = trailer[offset:offset + 64]
            if (len(rec) == 64 and sum(rec) % 256 == 0 and rec[0] == slot
                    and not any(rec[9:63])):
                length = int.from_bytes(rec[5:7], 'little')
                if BLOCK <= length <= _SLOT_SIZE and length % BLOCK == 0 \
                        and rec[7] == length // BLOCK:
                    generation = int.from_bytes(rec[1:5], 'little')
                    records[slot] = (generation, length, rec[8])

        slots = {}
        for slot, page_range in _SLOT_PAGES.items():
            payload = b''.join(pages[i] for i in page_range)
            length = BLOCK * (payload[126] + 1)
            if not (BLOCK <= length <= _SLOT_SIZE) or length % BLOCK:
                continue
            candidate = payload[:length]
            try:
                if any(sum(candidate[i:i + BLOCK]) % 256
                       for i in range(0, length, BLOCK)):
                    continue
                timings(candidate)
            except EdidError:
                continue
            slots[slot] = candidate
        return header_slot, records, slots

    def _recover(self):
        pages = self._read_all_pages()
        header_slot, records, slots = self._load_state(pages)

        confirmed = []
        for slot, (generation, length, checksum) in records.items():
            candidate = slots.get(slot)
            if candidate is not None and len(candidate) == length \
                    and sum(candidate) % 256 == checksum:
                confirmed.append((generation, slot, candidate))
        if confirmed:
            return max(confirmed)[2]

        if header_slot in slots:
            return slots[header_slot]
        if len(slots) == 1:
            return next(iter(slots.values()))
        return None

    # -- publishing --------------------------------------------------------

    def publish(self, sources, max_clock_khz, min_hz=60):
        if not isinstance(sources, (list, tuple)) or len(sources) != 2 \
                or not all(isinstance(src, (bytes, bytearray)) for src in sources):
            raise EdidError('invalid source')
        try:
            first_entries = _entries(bytes(sources[0]))
            second_entries = _entries(bytes(sources[1]))
        except EdidError:
            raise EdidError('invalid source') from None

        second = {_mode_key(mode) for mode, _raw in second_entries}
        common, seen = [], set()
        for mode, _raw in first_entries:
            key = _mode_key(mode)
            if key in seen:
                continue
            if key in second and mode.clock_khz <= max_clock_khz and mode.hz >= min_hz:
                seen.add(key)
                common.append(mode)
        if not common:
            raise EdidError('no common timing')

        blob = _build_publication(bytes(sources[0]), common)

        with self._publish_lock:
            pages = self._read_all_pages()
            header_slot, records, _slots = self._load_state(pages)
            target = 2 if header_slot == 1 else 1
            generation = 1 + max(
                [gen for gen, _length, _sum in records.values()] + [0])

            payload = blob + bytes(_SLOT_SIZE - len(blob))
            for offset, page_index in enumerate(_SLOT_PAGES[target]):
                self._medium.write_page(
                    page_index, payload[offset * BLOCK:(offset + 1) * BLOCK])

            trailer = bytearray(BLOCK)
            for slot, offset in ((1, 0), (2, 64)):
                if slot == target:
                    rec = _record(slot, generation, len(blob), sum(blob) % 256)
                elif slot in records:
                    gen, length, checksum = records[slot]
                    rec = _record(slot, gen, length, checksum)
                else:
                    rec = bytes(64)
                trailer[offset:offset + 64] = rec
            self._medium.write_page(_TRAILER_PAGE, bytes(trailer))

            header = bytearray(BLOCK)
            header[:4] = _BOARD_MAGIC
            header[4] = _LAYOUT_VERSION
            header[5] = target
            header[6:10] = generation.to_bytes(4, 'little')
            self._medium.write_page(_HEADER_PAGE, _seal(header))

        with self._cache_lock:
            self._cached = blob
        return blob
