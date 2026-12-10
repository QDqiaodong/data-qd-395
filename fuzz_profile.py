"""Fuzz power loss at every page / prefix position across repeated publishes."""

import random

from edid import BLOCK, EdidError, ProfileBoard, timings
from test_profile import (MemoryMedium, PowerFailMedium, build_edid, make_modes)


def main():
    rng = random.Random(20261210)
    modes = make_modes()
    sink_a = build_edid(modes)
    swapped = list(modes)
    swapped[0] = (1920, 1080, 280, 45, 148350)
    sink_b_alt = build_edid(swapped)

    medium = MemoryMedium()
    board = ProfileBoard(medium)
    full = board.publish((sink_a, build_edid(modes)), 300000)
    alt = board.publish((sink_a, sink_b_alt), 300000)
    assert len(timings(full)) == 52 and len(timings(alt)) == 51
    known = {full, alt}

    trials = 0
    for attempt in range(400):
        storage = [bytearray(p) for p in medium.pages]
        prefix = rng.randrange(0, BLOCK)
        fail = PowerFailMedium(storage, prefix)
        use_alt = attempt % 2 == 0
        try:
            ProfileBoard(fail).publish(
                (sink_a, sink_b_alt if use_alt else build_edid(modes)), 300000)
        except OSError:
            pass
        else:
            raise AssertionError('power-fail write should surface OSError')

        reopened = ProfileBoard(MemoryMedium(storage))
        recovered = reopened.current()
        assert recovered in known, (attempt, prefix,
                                    None if recovered is None else len(recovered))
        parsed = timings(recovered)
        assert len(parsed) in (51, 52)
        assert sum(m.preferred for m in parsed) == 1

        redone = reopened.publish(
            (sink_a, sink_b_alt if use_alt else build_edid(modes)), 300000)
        assert reopened.current() == redone
        assert ProfileBoard(MemoryMedium(storage)).current() == redone
        modes2 = timings(redone)
        assert len(modes2) == (51 if use_alt else 52)
        trials += 1

    # Rejection paths must never touch a medium under fuzzed inputs.
    for bad_sources, message in (
        ((b'', sink_b_alt), 'invalid source'),
        ((sink_a, b'x' * 256), 'invalid source'),
    ):
        storage = [bytearray(p) for p in medium.pages]
        mb = MemoryMedium(storage)
        before = [mb.read_page(i) for i in range(20)]
        try:
            ProfileBoard(mb).publish(bad_sources, 300000)
        except EdidError as error:
            assert str(error) == message
        else:
            raise AssertionError('rejection expected')
        assert [mb.read_page(i) for i in range(20)] == before
        trials += 1

    print(f'{trials} fuzz trials passed; recovery never produced a mixed blob')


if __name__ == '__main__':
    main()
