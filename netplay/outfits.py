"""Map both trainer animation sets into one shared 16-colour OBJ palette."""
from pathlib import Path
import sys


def outfit(frames: bytes, colour: int, female: bool) -> bytes:
    cap = 9 + colour % 5
    jacket = (5, 14, 15, 7)[colour // 5]
    result = bytearray()
    # Source images are 16x32, stored as eight 8x8 tiles per frame. Keep
    # skin, hair and outlines separate from the cap and jacket indices.
    for offset, value in enumerate(frames):
        y = (offset // 64 % 4) * 8 + offset // 4 % 8
        ink = [0, 3, 1, 2, 3, 5, 4, 6, 3, 7, 6, cap, cap, 11, 14, 8]
        if y < 23:
            if female:
                ink[9], ink[10] = cap, 6
                ink[11], ink[12] = 7, jacket
            else:
                ink[12] = 4 if y >= 16 else cap
        else:
            if female:
                ink[5], ink[7], ink[11], ink[12] = jacket, jacket, cap, cap
            else:
                ink[11], ink[12] = cap, jacket
        result.append(ink[value & 15] | ink[value >> 4] << 4)
    return bytes(result)


def build(paths):
    pixels = bytearray()
    for gender in range(2):
        normal, run = [Path(name).read_bytes() for name in paths[gender * 2:gender * 2 + 2]]
        # Same animation order as sPicTable_RedNormal and sPicTable_GreenNormal.
        frames = normal + run[3 * 256:]
        if len(frames) != 20 * 256:
            raise ValueError("unexpected trainer animation size")
        for colour in range(20):
            pixels.extend(outfit(frames, colour, bool(gender)))
    Path(paths[-1]).write_bytes(pixels)


if __name__ == "__main__":
    build(sys.argv[1:])
