from edid import EdidError, choose, timings
from sample import fixture


def main():
    blob = fixture()
    modes = timings(blob)
    full, fallback = (choose(modes, limit) for limit in (150000, 75000))
    assert (full.width, full.height, full.hz) == (1920, 1080, 60)
    assert (fallback.width, fallback.height, fallback.hz) == (1280, 720, 60)
    print('150 MHz: 1920x1080 @ 60 Hz; 75 MHz: 1280x720 @ 60 Hz')
    try:
        timings(blob[:-1] + bytes([blob[-1] ^ 1]))
    except EdidError as error:
        print('Invalid extension rejected:', error)
    else:
        raise AssertionError('bad checksum accepted')


if __name__ == '__main__':
    main()
