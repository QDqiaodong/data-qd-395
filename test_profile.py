"""Acceptance tests for ProfileBoard: common-mode publication and recovery."""

import threading
import time
import unittest

from edid import BLOCK, EdidError, ProfileBoard, Timing, choose, timings
from sample import seal


def descriptor(clock, width, height, hblank, vblank):
    data = bytearray(18)
    data[:2] = (clock // 10).to_bytes(2, 'little')
    data[2:8] = bytes((width % 256, hblank % 256, (width >> 8) * 16 + (hblank >> 8),
                       height % 256, vblank % 256, (height >> 8) * 16 + (vblank >> 8)))
    data[8:12] = bytes((40, 32, 0x55, 0))
    data[17] = 0x1e
    return data


def build_edid(modes):
    """Build a sealed EDID 1.4 blob; first mode is the base-block preferred."""
    count = len(modes)
    cta_blocks = (max(0, count - 4) + 5) // 6
    base = bytearray(BLOCK)
    base[:8] = bytes.fromhex('00ffffffffffff00')
    base[8:10] = bytes.fromhex('4c2d')
    base[16:20] = b'\x01\x20\x01\x04'
    base[24] = 2
    base[126] = cta_blocks
    for slot in range(4):
        start = 54 + 18 * slot
        if slot < count:
            w, h, hb, vb, clock = modes[slot]
            base[start:start + 18] = descriptor(clock, w, h, hb, vb)
        else:
            base[start:start + 18] = b'\x00\x00\x00\x10' + b'\x00' * 14
    blob = seal(base)
    index = 4
    for _ in range(cta_blocks):
        cta = bytearray(BLOCK)
        cta[0], cta[1], cta[2] = 2, 3, 4
        for slot in range(6):
            if index < count:
                w, h, hb, vb, clock = modes[index]
                start = 4 + 18 * slot
                cta[start:start + 18] = descriptor(clock, w, h, hb, vb)
                index += 1
        blob += seal(cta)
    assert len(timings(blob)) == count
    return blob


def make_modes():
    modes = [(1920, 1080, 280, 45, 148500),      # 1080p60 preferred
             (1280, 720, 370, 30, 74250)]        # 720p60, largest area below it
    for i in range(50):
        width = 640 + 12 * i                      # max 1228 x 600 < 720p area
        height = 480 + 8 * (i % 5)
        hblank = 160 + (i % 7) * 16
        vblank = 24 + (i % 13)
        htotal, vtotal = width + hblank, height + vblank
        clock = 10 * ((60 * htotal * vtotal + 9999) // 10000)
        assert clock < 74250
        modes.append((width, height, hblank, vblank, clock))
    keys = {(w, h, w + hb, h + vb, c) for w, h, hb, vb, c in modes}
    assert len(keys) == len(modes) == 52
    return modes


class MemoryMedium:
    def __init__(self, pages=None):
        self.pages = pages if pages is not None else [bytearray(BLOCK) for _ in range(20)]

    def read_page(self, index):
        if not 0 <= index <= 19:
            raise OSError('bad page index')
        return bytes(self.pages[index])

    def write_page(self, index, data):
        if not 0 <= index <= 19:
            raise OSError('bad page index')
        if len(data) != BLOCK:
            raise OSError('bad page size')
        self.pages[index] = bytearray(data)


class BlockingMedium(MemoryMedium):
    def __init__(self, pages):
        super().__init__(pages)
        self.gate = threading.Event()
        self.blocked = threading.Event()

    def write_page(self, index, data):
        self.blocked.set()
        if not self.gate.wait(5):
            raise OSError('write stalled')
        super().write_page(index, data)


class PowerFailMedium(MemoryMedium):
    """Retain only an arbitrary prefix of every faulted page, then fault."""

    def __init__(self, pages, prefix_len):
        super().__init__(pages)
        self.prefix_len = prefix_len
        self.faulted = False

    def write_page(self, index, data):
        if not self.faulted:
            self.faulted = True
            keep = self.prefix_len % BLOCK
            self.pages[index] = bytearray(data[:keep]) + bytearray(BLOCK - keep)
            raise OSError('power loss during write')
        super().write_page(index, data)


class ProfileBoardTests(unittest.TestCase):
    def setUp(self):
        self.modes = make_modes()
        self.sink_a = build_edid(self.modes)
        self.sink_b = build_edid(self.modes)

    def test_first_publish_52_modes_nine_blocks(self):
        medium = MemoryMedium()
        board = ProfileBoard(medium)
        self.assertIsNone(board.current())

        blob = board.publish((self.sink_a, self.sink_b), 300000)
        self.assertEqual(len(blob), 9 * BLOCK)
        modes = timings(blob)
        self.assertEqual(len(modes), 52)
        self.assertEqual(sum(m.preferred for m in modes), 1)
        self.assertEqual((modes[0].width, modes[0].height), (1920, 1080))
        self.assertEqual(choose(modes, 300000), modes[0])
        self.assertEqual(board.current(), blob)
        self.assertEqual(ProfileBoard(medium).current(), blob)

    def test_swap_to_near_rate_publishes_51_with_720p_preferred(self):
        medium = MemoryMedium()
        board = ProfileBoard(medium)
        board.publish((self.sink_a, self.sink_b), 300000)

        swapped = list(self.modes)
        swapped[0] = (1920, 1080, 280, 45, 148350)   # ~59.94 Hz, other clock
        sink_b2 = build_edid(swapped)
        blob = board.publish((self.sink_a, sink_b2), 300000)
        modes = timings(blob)
        self.assertEqual(len(modes), 51)
        self.assertEqual(sum(m.preferred for m in modes), 1)
        preferred = choose(modes, 300000)
        self.assertEqual((preferred.width, preferred.height), (1280, 720))
        self.assertEqual(preferred, modes[0])
        self.assertEqual(board.current(), blob)
        self.assertNotIn(1920, {m.width for m in modes if m.height == 1080})
        self.assertEqual(ProfileBoard(medium).current(), blob)

    def test_invalid_sources_and_no_common_mode_leave_medium_untouched(self):
        medium = MemoryMedium()
        board = ProfileBoard(medium)
        good = board.publish((self.sink_a, self.sink_b), 300000)
        snapshot = [medium.read_page(i) for i in range(20)]

        # Checksum-correct blob whose CTA data block overruns its collection.
        broken_block = bytearray(self.sink_b[BLOCK:2 * BLOCK])
        broken_block[2:5] = bytes((5, 0, 0x41))
        malformed = self.sink_b[:BLOCK] + seal(broken_block) + self.sink_b[2 * BLOCK:]
        with self.assertRaisesRegex(EdidError, 'invalid source'):
            board.publish((self.sink_a, malformed), 300000)
        self.assertEqual([medium.read_page(i) for i in range(20)], snapshot)
        self.assertEqual(board.current(), good)

        with self.assertRaisesRegex(EdidError, 'invalid source'):
            board.publish((b'not an edid', self.sink_b), 300000)
        self.assertEqual([medium.read_page(i) for i in range(20)], snapshot)

        with self.assertRaisesRegex(EdidError, 'no common timing'):
            board.publish((self.sink_a, self.sink_b), 1000)
        self.assertEqual([medium.read_page(i) for i in range(20)], snapshot)
        self.assertEqual(board.current(), good)

    def test_read_returns_old_bytes_while_write_waits(self):
        medium = MemoryMedium()
        board = ProfileBoard(medium)
        old = board.publish((self.sink_a, self.sink_b), 300000)

        swapped = list(self.modes)
        swapped[0] = (1920, 1080, 280, 45, 148350)
        blocking = BlockingMedium([bytearray(p) for p in medium.pages])
        board2 = ProfileBoard(blocking)
        self.assertEqual(board2.current(), old)

        outcome = {}

        def worker():
            outcome['blob'] = board2.publish(
                (self.sink_a, build_edid(swapped)), 300000)

        thread = threading.Thread(target=worker)
        thread.start()
        self.assertTrue(blocking.blocked.wait(2))

        start = time.monotonic()
        self.assertEqual(board.current(), old)
        self.assertLess(time.monotonic() - start, 1.0)
        start = time.monotonic()
        self.assertEqual(board2.current(), old)
        self.assertLess(time.monotonic() - start, 1.0)

        blocking.gate.set()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        new_blob = outcome['blob']
        self.assertEqual(len(timings(new_blob)), 51)
        self.assertEqual(board2.current(), new_blob)
        self.assertEqual(ProfileBoard(MemoryMedium(blocking.pages)).current(), new_blob)

    def test_partial_page_power_loss_reopens_without_mixed_blob(self):
        medium = MemoryMedium()
        board = ProfileBoard(medium)
        old = board.publish((self.sink_a, self.sink_b), 300000)

        swapped = list(self.modes)
        swapped[0] = (1920, 1080, 280, 45, 148350)
        attempted = board.publish((self.sink_a, build_edid(swapped)), 300000)
        self.assertEqual(len(timings(attempted)), 51)

        for prefix in (0, 7, 63, 64, 65, 127):
            storage = [bytearray(p) for p in medium.pages]
            fail = PowerFailMedium(storage, prefix)
            failing_board = ProfileBoard(fail)
            with self.assertRaises(OSError):
                failing_board.publish((self.sink_a, self.sink_b), 300000)

            recovered = ProfileBoard(MemoryMedium(storage)).current()
            self.assertIn(recovered, (old, attempted))
            self.assertEqual(len(recovered) % BLOCK, 0)
            modes = timings(recovered)
            self.assertIn(len(modes), (51, 52))
            self.assertEqual(sum(m.preferred for m in modes), 1)

            retry_board = ProfileBoard(MemoryMedium(storage))
            redone = retry_board.publish((self.sink_a, self.sink_b), 300000)
            redone_modes = timings(redone)
            self.assertEqual(len(redone_modes), 52)
            preferred = choose(redone_modes, 300000)
            self.assertEqual((preferred.width, preferred.height), (1920, 1080))
            self.assertEqual(retry_board.current(), redone)
            self.assertEqual(ProfileBoard(MemoryMedium(storage)).current(), redone)

    def test_input_validation_and_refresh_floor(self):
        medium = MemoryMedium()
        board = ProfileBoard(medium)
        for bad in ((self.sink_a,), (self.sink_a, self.sink_b, self.sink_a),
                    (memoryview(self.sink_a), self.sink_b), 'not-a-sequence'):
            with self.assertRaisesRegex(EdidError, 'invalid source'):
                board.publish(bad, 300000)
        self.assertIsNone(board.current())

        # Exact rational floor: the ~59.94 Hz mode fails a 59.95 Hz floor,
        # while every other mode (built at exactly 60 Hz) still passes.
        swapped = list(self.modes)
        swapped[0] = (1920, 1080, 280, 45, 148350)
        swapped_edid = build_edid(swapped)
        blob = board.publish((swapped_edid, swapped_edid), 300000, min_hz=59)
        self.assertEqual(len(timings(blob)), 52)
        from fractions import Fraction
        near_rate = next(m for m in timings(blob) if m.width == 1920)
        self.assertLess(near_rate.hz, Fraction(60))
        narrowed = board.publish((swapped_edid, swapped_edid), 300000,
                                 min_hz=Fraction(5995, 100))
        self.assertEqual(len(timings(narrowed)), 51)
        with self.assertRaisesRegex(EdidError, 'no common timing'):
            board.publish((swapped_edid, swapped_edid), 300000, min_hz=61)

    def test_tie_breaks_use_totals_and_first_sink_preference(self):
        # Two identical-area, identical-rate modes differing only in blanking.
        base_modes = [(1024, 768, 176, 38, 78750),
                      (1024, 768, 200, 38, 80000)]
        first = build_edid(base_modes)
        second = build_edid(list(reversed(base_modes)))
        board = ProfileBoard(MemoryMedium())
        blob = board.publish((first, second), 300000)
        preferred = next(m for m in timings(blob) if m.preferred)
        # First sink's preferred (first descriptor) survives, regardless of order.
        self.assertEqual((preferred.horizontal_total, preferred.clock_khz),
                         (1200, 78750))

        # Fallback tie-break (area, hz, -clock, then totals): smaller totals win.
        from edid import _select_preferred
        candidates = timings(build_edid(base_modes))
        stripped = [Timing(m.width, m.height, m.horizontal_total,
                           m.vertical_total, m.clock_khz, False)
                    for m in candidates]
        chosen = _select_preferred(stripped, None)
        self.assertEqual(chosen.horizontal_total, 1200)
        self.assertEqual(chosen.clock_khz, 78750)

    def test_legacy_helpers_unchanged(self):
        from sample import fixture

        fixture_modes = timings(fixture())
        self.assertEqual(len(fixture_modes), 2)
        self.assertEqual(choose(fixture_modes, 150000), fixture_modes[0])
        self.assertEqual(choose(fixture_modes, 75000).width, 1280)
        self.assertIsNone(choose(fixture_modes, 1000))

        modes = timings(self.sink_a)
        self.assertEqual(choose(modes, 300000), modes[0])
        self.assertIsNone(choose(modes, 1000))


if __name__ == '__main__':
    unittest.main()
