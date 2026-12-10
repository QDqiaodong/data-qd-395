# EDID display timing selection

`edid.timings()` extracts progressive detailed timings from an EDID 1.4 base block and CTA revision 3 extension blocks. It verifies the length and checksum of every block before returning modes. Other extension types, established and standard timing lists, interlaced descriptors and CTA video codes are outside this profile. `choose()` selects a mode within the supplied pixel-clock budget and refresh floor. Mode selection uses exact rational refresh, preferring the base block's preferred timing when eligible. It does not program the display hardware.

Python 3.11 standard library. `sample.py` creates synthetic display metadata. The demo chooses 1080p at 60 Hz with a 150 MHz clock budget and 720p at 60 Hz with 75 MHz, then rejects a corrupt extension.

```sh
python3 -B -m unittest -v
python3 -B demo.py
```
