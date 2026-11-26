"""DataMatrix ECC 200 (ISO/IEC 16022) without outside packages (v0.37).

Only what labels for cassettes and slides need: ASCII encodation (two digits share one codeword, so a case and
cassette number such as "10926/26-000001" fits a 16 × 16 symbol of about 5 mm), square symbols up to 44 × 44 and
the rectangular ones for narrow labels, Reed-Solomon error correction in one block.

    encode("10926/26-000001")                 -> list of rows, 1 = dark module (quiet zone not included)
    encode("…", shape="rect")                 -> the smallest rectangular symbol it fits (8×18 … 16×48)
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Size:
    rows: int
    cols: int
    region_rows: int       # data region without the finder pattern
    region_cols: int
    data: int              # data codewords
    ecc: int               # error correction codewords

    @property
    def square(self) -> bool:
        return self.rows == self.cols

    @property
    def regions_v(self) -> int:
        return self.rows // (self.region_rows + 2)

    @property
    def regions_h(self) -> int:
        return self.cols // (self.region_cols + 2)


SIZES = (
    Size(10, 10, 8, 8, 3, 5), Size(12, 12, 10, 10, 5, 7), Size(14, 14, 12, 12, 8, 10),
    Size(16, 16, 14, 14, 12, 12), Size(18, 18, 16, 16, 18, 14), Size(20, 20, 18, 18, 22, 18),
    Size(22, 22, 20, 20, 30, 20), Size(24, 24, 22, 22, 36, 24), Size(26, 26, 24, 24, 44, 28),
    Size(32, 32, 14, 14, 62, 36), Size(36, 36, 16, 16, 86, 42), Size(40, 40, 18, 18, 114, 48),
    Size(44, 44, 20, 20, 144, 56),
    Size(8, 18, 6, 16, 5, 7), Size(8, 32, 6, 14, 10, 11), Size(12, 26, 10, 24, 16, 14),
    Size(12, 36, 10, 16, 22, 18), Size(16, 36, 14, 16, 32, 24), Size(16, 48, 14, 22, 49, 28),
)


class TooLong(ValueError):
    pass


# ---------------------------------------------------------------- encodation

def plain(text: str) -> str:
    """Letters with diacritics as plain ASCII letters ('Š' -> 'S', 'Đ' -> 'D'): a barcode reader in keyboard mode
    types only what the US layout has, so only ASCII goes into the symbol."""
    import unicodedata
    text = text.replace("Đ", "D").replace("đ", "d")
    return "".join(ch for ch in unicodedata.normalize("NFKD", text) if ord(ch) < 128)


def ascii_codewords(text: str) -> list[int]:
    data = plain(text).encode("latin-1")
    out: list[int] = []
    i = 0
    while i < len(data):
        c = data[i]
        if 48 <= c <= 57 and i + 1 < len(data) and 48 <= data[i + 1] <= 57:
            out.append(130 + (c - 48) * 10 + (data[i + 1] - 48))
            i += 2
            continue
        if c > 127:
            out += [235, c - 127]          # upper shift
        else:
            out.append(c + 1)
        i += 1
    return out


def _pad(codewords: list[int], capacity: int) -> list[int]:
    out = list(codewords)
    if len(out) < capacity:
        out.append(129)
    while len(out) < capacity:
        pos = len(out) + 1
        v = 129 + ((149 * pos) % 253) + 1
        out.append(v - 254 if v > 254 else v)
    return out


# ---------------------------------------------------------------- Reed-Solomon over GF(256), polynomial 0x12D

_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x12D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _mul(a: int, b: int) -> int:
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _generator(n: int) -> list[int]:
    g = [1]
    for i in range(1, n + 1):          # roots α^1 … α^n
        nxt = [0] * (len(g) + 1)
        for j, coef in enumerate(g):
            nxt[j] ^= coef
            nxt[j + 1] ^= _mul(coef, _EXP[i])
        g = nxt
    return g


def reed_solomon(data: list[int], n: int) -> list[int]:
    g = _generator(n)
    rem = [0] * n
    for d in data:
        f = d ^ rem[0]
        rem = rem[1:] + [0]
        if f:
            for j in range(n):
                rem[j] ^= _mul(f, g[j + 1])
    return rem


# ---------------------------------------------------------------- module placement (ISO/IEC 16022 Annex F)

def _place(nrow: int, ncol: int, cw: list[int]) -> list[list[int]]:
    a: list[list[int | None]] = [[None] * ncol for _ in range(nrow)]

    def module(r, c, k, bit):
        if r < 0:
            r += nrow
            c += 4 - ((nrow + 4) % 8)
        if c < 0:
            c += ncol
            r += 4 - ((ncol + 4) % 8)
        a[r][c] = (cw[k] >> (8 - bit)) & 1

    def utah(r, c, k):
        for bit, (dr, dc) in enumerate(((-2, -2), (-2, -1), (-1, -2), (-1, -1), (-1, 0), (0, -2), (0, -1), (0, 0)), 1):
            module(r + dr, c + dc, k, bit)

    def corner(k, cells):
        for bit, (r, c) in enumerate(cells, 1):
            module(r, c, k, bit)

    k, r, c = 0, 4, 0
    while True:
        if r == nrow and c == 0:
            corner(k, ((nrow - 1, 0), (nrow - 1, 1), (nrow - 1, 2), (0, ncol - 2), (0, ncol - 1),
                       (1, ncol - 1), (2, ncol - 1), (3, ncol - 1)))
            k += 1
        if r == nrow - 2 and c == 0 and ncol % 4:
            corner(k, ((nrow - 3, 0), (nrow - 2, 0), (nrow - 1, 0), (0, ncol - 4), (0, ncol - 3),
                       (0, ncol - 2), (0, ncol - 1), (1, ncol - 1)))
            k += 1
        if r == nrow - 2 and c == 0 and ncol % 8 == 4:
            corner(k, ((nrow - 3, 0), (nrow - 2, 0), (nrow - 1, 0), (0, ncol - 2), (0, ncol - 1),
                       (1, ncol - 1), (2, ncol - 1), (3, ncol - 1)))
            k += 1
        if r == nrow + 4 and c == 2 and ncol % 8 == 0:
            corner(k, ((nrow - 1, 0), (nrow - 1, ncol - 1), (0, ncol - 3), (0, ncol - 2), (0, ncol - 1),
                       (1, ncol - 3), (1, ncol - 2), (1, ncol - 1)))
            k += 1
        while True:                                    # up and to the right
            if r < nrow and c >= 0 and a[r][c] is None:
                utah(r, c, k)
                k += 1
            r -= 2
            c += 2
            if not (r >= 0 and c < ncol):
                break
        r += 1
        c += 3
        while True:                                    # down and to the left
            if r >= 0 and c < ncol and a[r][c] is None:
                utah(r, c, k)
                k += 1
            r += 2
            c -= 2
            if not (r < nrow and c >= 0):
                break
        r += 3
        c += 1
        if not (r < nrow or c < ncol):
            break
    if a[nrow - 1][ncol - 1] is None:                  # unused corner of some sizes: fixed pattern
        a[nrow - 1][ncol - 1] = a[nrow - 2][ncol - 2] = 1
        a[nrow - 1][ncol - 2] = a[nrow - 2][ncol - 1] = 0
    return [[v or 0 for v in row] for row in a]


def choose_size(n_codewords: int, shape: str = "square") -> Size:
    for s in SIZES:
        if (s.square if shape == "square" else not s.square) and s.data >= n_codewords:
            return s
    if shape != "square":
        return choose_size(n_codewords, "square")
    raise TooLong(f"Previše podataka za DataMatrix ({n_codewords} kodnih reči)")


def encode(text: str, shape: str = "square") -> list[list[int]]:
    """Modules of the symbol, row by row (1 = dark), without the quiet zone."""
    cw = ascii_codewords(text)
    size = choose_size(len(cw), shape)
    data = _pad(cw, size.data)
    allcw = data + reed_solomon(data, size.ecc)
    rh, rw = size.region_rows, size.region_cols
    nv, nh = size.regions_v, size.regions_h
    area = _place(rh * nv, rw * nh, allcw)
    m = [[0] * size.cols for _ in range(size.rows)]
    for vr in range(nv):
        for hr in range(nh):
            r0, c0 = vr * (rh + 2), hr * (rw + 2)
            for j in range(rw + 2):
                m[r0][c0 + j] = 1 if j % 2 == 0 else 0         # top: alternating
                m[r0 + rh + 1][c0 + j] = 1                    # bottom: solid
            for i in range(rh + 2):
                m[r0 + i][c0] = 1                             # left: solid
                m[r0 + i][c0 + rw + 1] = 1 if i % 2 else 0    # right: alternating
            for i in range(rh):
                for j in range(rw):
                    m[r0 + 1 + i][c0 + 1 + j] = area[vr * rh + i][hr * rw + j]
    return m
