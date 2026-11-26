"""QR code (ISO/IEC 18004) without outside packages (v0.42).

Only what the case code needs: byte mode, versions 1 to 4, error correction level Q (25 % of the symbol can be
damaged, a smudged sheet still scans) or M, the best of the eight masks by the standard's penalty rules.
A case number such as "15000/26" fits version 1 (21 × 21 modules).

    encode("1234/26")          -> list of rows, 1 = dark module (quiet zone of 4 modules not included)
"""
from __future__ import annotations

# (total codewords, {level: (ec codewords per block, number of blocks)}) for versions 1..4
_VERSIONS = {
    1: (26, {"M": (10, 1), "Q": (13, 1)}),
    2: (44, {"M": (16, 1), "Q": (22, 1)}),
    3: (70, {"M": (26, 1), "Q": (18, 2)}),
    4: (100, {"M": (18, 2), "Q": (26, 2)}),
}
_FORMAT_LEVEL = {"L": 1, "M": 0, "Q": 3, "H": 2}


class TooLong(ValueError):
    pass


# ---------------------------------------------------------------- Reed-Solomon over GF(256), polynomial 0x11D

def _mul(x: int, y: int) -> int:
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _divisor(degree: int) -> list[int]:
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _mul(root, 0x02)
    return result


def _remainder(data: list[int], divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _mul(coef, factor)
    return result


# ---------------------------------------------------------------- data codewords

def _data_capacity(version: int, level: str) -> int:
    total, levels = _VERSIONS[version]
    ec, blocks = levels[level]
    return total - ec * blocks


def _codewords(data: bytes, version: int, level: str) -> list[int]:
    cap = _data_capacity(version, level)
    bits: list[int] = []

    def put(value: int, n: int):
        bits.extend((value >> i) & 1 for i in range(n - 1, -1, -1))

    put(0b0100, 4)                    # byte mode
    put(len(data), 8)                 # character count (versions 1-9)
    for b in data:
        put(b, 8)
    put(0, min(4, cap * 8 - len(bits)))
    put(0, (-len(bits)) % 8)
    out = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0xEC
    while len(out) < cap:
        out.append(pad)
        pad ^= 0xEC ^ 0x11
    # split into blocks, add error correction, interleave
    total, levels = _VERSIONS[version]
    ec, nblocks = levels[level]
    short = total // nblocks - ec           # data codewords in a short block
    nlong = total % nblocks
    div = _divisor(ec)
    blocks, k = [], 0
    for i in range(nblocks):
        n = short + (1 if i >= nblocks - nlong else 0)
        d = out[k:k + n]
        k += n
        blocks.append((d, _remainder(d, div)))
    result = []
    for i in range(max(len(d) for d, _ in blocks)):
        result += [d[i] for d, _ in blocks if i < len(d)]
    for i in range(ec):
        result += [e[i] for _, e in blocks]
    return result


# ---------------------------------------------------------------- matrix

class _Matrix:
    def __init__(self, version: int):
        self.version = version
        self.size = version * 4 + 17
        self.dark = [[False] * self.size for _ in range(self.size)]
        self.func = [[False] * self.size for _ in range(self.size)]
        self._function_patterns()

    def _set(self, x: int, y: int, dark: bool):
        self.dark[y][x] = dark
        self.func[y][x] = True

    def _function_patterns(self):
        n = self.size
        for i in range(n):
            self._set(6, i, i % 2 == 0)
            self._set(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (n - 4, 3), (3, n - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < n and 0 <= y < n:
                        self._set(x, y, max(abs(dx), abs(dy)) not in (2, 4))
        if self.version > 1:
            p = n - 7
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    self._set(p + dx, p + dy, max(abs(dx), abs(dy)) != 1)
        self.format_bits("M", 0)              # reserve the format areas

    def format_bits(self, level: str, mask: int):
        n = self.size
        data = _FORMAT_LEVEL[level] << 3 | mask
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = (data << 10 | rem) ^ 0x5412

        def bit(i):
            return (bits >> i) & 1 == 1

        for i in range(6):
            self._set(8, i, bit(i))
        self._set(8, 7, bit(6))
        self._set(8, 8, bit(7))
        self._set(7, 8, bit(8))
        for i in range(9, 15):
            self._set(14 - i, 8, bit(i))
        for i in range(8):
            self._set(n - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self._set(8, n - 15 + i, bit(i))
        self._set(8, n - 8, True)            # the dark module

    def place(self, codewords: list[int]):
        n = self.size
        i = 0
        total = len(codewords) * 8
        right = n - 1
        while right >= 1:
            if right == 6:
                right = 5
            for vert in range(n):
                for j in range(2):
                    x = right - j
                    upward = ((right + 1) & 2) == 0
                    y = n - 1 - vert if upward else vert
                    if not self.func[y][x] and i < total:
                        self.dark[y][x] = (codewords[i >> 3] >> (7 - (i & 7))) & 1 == 1
                        i += 1
            right -= 2

    def apply_mask(self, mask: int):
        for y in range(self.size):
            for x in range(self.size):
                if not self.func[y][x] and _MASKS[mask](x, y):
                    self.dark[y][x] = not self.dark[y][x]


_MASKS = (
    lambda x, y: (x + y) % 2 == 0,
    lambda x, y: y % 2 == 0,
    lambda x, y: x % 3 == 0,
    lambda x, y: (x + y) % 3 == 0,
    lambda x, y: (x // 3 + y // 2) % 2 == 0,
    lambda x, y: x * y % 2 + x * y % 3 == 0,
    lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
)


def _penalty(m: list[list[bool]]) -> int:
    n = len(m)
    score = 0
    lines = [row for row in m] + [[m[y][x] for y in range(n)] for x in range(n)]
    finder = [True, False, True, True, True, False, True]
    for line in lines:
        run, prev = 0, None
        for v in line:
            if v == prev:
                run += 1
            else:
                if run >= 5:
                    score += 3 + run - 5
                run, prev = 1, v
        if run >= 5:
            score += 3 + run - 5
        padded = [False] * 4 + list(line) + [False] * 4
        for i in range(len(padded) - 6):
            if padded[i:i + 7] == finder and (not any(padded[max(0, i - 4):i]) and i >= 4
                                               or not any(padded[i + 7:i + 11]) and i + 11 <= len(padded)):
                score += 40
    for y in range(n - 1):
        for x in range(n - 1):
            if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                score += 3
    dark = sum(v for row in m for v in row)
    score += 10 * (abs(dark * 20 - n * n * 10) // (n * n))
    return score


def encode(text: str, level: str = "Q") -> list[list[int]]:
    """The QR symbol of `text` (encoded as UTF-8 bytes) in the smallest version 1-4 that holds it."""
    data = text.encode("utf-8")
    for version in sorted(_VERSIONS):
        if len(data) <= _data_capacity(version, level) - 2:
            break
    else:
        raise TooLong(f"„{text}” je predugačak za QR kod (najviše {_data_capacity(4, level) - 2} znakova).")
    codewords = _codewords(data, version, level)
    best, best_score = None, None
    for mask in range(8):
        mx = _Matrix(version)
        mx.place(codewords)
        mx.apply_mask(mask)
        mx.format_bits(level, mask)
        s = _penalty(mx.dark)
        if best_score is None or s < best_score:
            best, best_score = mx, s
    return [[1 if v else 0 for v in row] for row in best.dark]
