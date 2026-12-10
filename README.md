# EDID display timing selection

`edid.timings()` extracts progressive detailed timings from an EDID 1.4 base block and CTA revision 3 extension blocks. It verifies the length and checksum of every block before returning modes. Other extension types, established and standard timing lists, interlaced descriptors and CTA video codes are outside this profile. `choose()` selects a mode within the supplied pixel-clock budget and refresh floor. Mode selection uses exact rational refresh, preferring the base block's preferred timing when eligible. It does not program the display hardware.

`edid.ProfileBoard(medium)` publishes the timing intersection of two sink EDIDs onto a paged medium (20 pages of 128 bytes each, exposed through `read_page` / `write_page`). `publish((first_edid, second_edid), max_clock_khz, min_hz=60)` validates both complete EDIDs, keeps modes whose resolution, horizontal total, vertical total and pixel clock match on both ends and satisfy the budget and exact refresh floor, and returns the sealed EDID bytes it wrote. The first sink's preferred mode stays preferred while still eligible; otherwise `choose()`-style priorities apply, with total pixel counts breaking exact ties. Invalid inputs raise `EdidError('invalid source')`, an empty intersection raises `EdidError('no common timing')`, and neither rejection touches the medium. `current()` returns the last successful publication (`None` before the first one), stays readable while a later publication is in flight, and reconstructing a `ProfileBoard` over the same medium after a torn power-loss write recovers either the previous publication or the complete new one.

Python 3.11 standard library. `sample.py` creates synthetic display metadata. The demo chooses 1080p at 60 Hz with a 150 MHz clock budget and 720p at 60 Hz with 75 MHz, then rejects a corrupt extension.

```sh
python3 -B -m unittest -v
python3 -B demo.py
python3 -B fuzz_profile.py
```
