"""Q16.16 fixed-point math and a deterministic random generator.

Lockstep multiplayer only works if every machine computes bit-identical game states, so the
simulation never touches floats. Values are Python ints holding x * 65536, saturated to the
signed 32-bit range like the C++ engines this design comes from. Rounding is always toward
negative infinity (arithmetic shift), and the same on every platform.
"""

from __future__ import annotations

FRAC_BITS = 16
ONE = 1 << FRAC_BITS
HALF = ONE >> 1
MAX = 2**31 - 1
MIN = -(2**31)


def sat(v: int) -> int:
    return MAX if v > MAX else MIN if v < MIN else v


def from_int(n: int) -> int:
    return sat(n << FRAC_BITS)


def from_ratio(num: int, den: int) -> int:
    """Exact conversion of a rational constant, e.g. from_ratio(3, 2) == 1.5."""
    return sat((num << FRAC_BITS) // den)


def to_float(f: int) -> float:
    """For display and debugging only; never feed the result back into the simulation."""
    return f / ONE


def mul(a: int, b: int) -> int:
    return sat((a * b) >> FRAC_BITS)


def div(a: int, b: int) -> int:
    if b == 0:
        raise ZeroDivisionError("fixed-point division by zero")
    return sat((a << FRAC_BITS) // b)


def sqrt(a: int) -> int:
    if a < 0:
        raise ValueError("sqrt of a negative number")
    return _isqrt(a << FRAC_BITS)


def length(dx: int, dy: int) -> int:
    """sqrt(dx^2 + dy^2) without the overflow that mul(dx, dx) would hit for long vectors."""
    return _isqrt(dx * dx + dy * dy)


def _isqrt(n: int) -> int:
    """Integer square root by Newton's method (math.isqrt would do; kept explicit for ports)."""
    if n < 2:
        return n
    x = 1 << ((n.bit_length() + 1) // 2)
    while True:
        y = (x + n // x) >> 1
        if y >= x:
            return x
        x = y


# Angles are integers in "binary degrees": a full turn is 4096 units.
TURN = 4096
_QUARTER = TURN // 4


def _atan_inv(n: int, prec: int) -> int:
    """atan(1/n) * 2^prec, by the alternating series, with exact big-int arithmetic."""
    total, term, k = 0, (1 << prec) // n, 0
    while term:
        total += term // (2 * k + 1) if k % 2 == 0 else -(term // (2 * k + 1))
        term //= n * n
        k += 1
    return total


def _build_sine_table() -> list[int]:
    """Quarter-wave sine table in Q16.16, computed with integers only.

    pi comes from Machin's formula and sin from its Taylor series, both at 96 bits of
    precision, so the table is the same on every machine and every Python version (a
    float math.sin could differ in the last bit between C libraries).
    """
    prec = 96
    one = 1 << prec
    half_pi = 2 * (4 * _atan_inv(5, prec) - _atan_inv(239, prec))
    table = []
    for step in range(_QUARTER + 1):
        x = half_pi * step // _QUARTER
        x2 = x * x >> prec
        term, total, k = x, 0, 1
        while term:
            total += term
            term = -(term * x2 >> prec) // ((k + 1) * (k + 2))
            k += 2
        # Round to nearest Q16.16 value.
        table.append(min(ONE, (total + (one >> (FRAC_BITS + 1))) >> (prec - FRAC_BITS)))
    return table


SINE_TABLE = _build_sine_table()


def sin(angle: int) -> int:
    a = angle % TURN
    q, r = divmod(a, _QUARTER)
    if q == 0:
        return SINE_TABLE[r]
    if q == 1:
        return SINE_TABLE[_QUARTER - r]
    if q == 2:
        return -SINE_TABLE[r]
    return -SINE_TABLE[_QUARTER - r]


def cos(angle: int) -> int:
    return sin(angle + _QUARTER)


class Rng:
    """xorshift32: tiny, fast and identical everywhere. Part of the hashed game state."""

    def __init__(self, seed: int):
        self.state = (seed & 0xFFFFFFFF) or 0x9E3779B9

    def next_u32(self) -> int:
        x = self.state
        x ^= (x << 13) & 0xFFFFFFFF
        x ^= x >> 17
        x ^= (x << 5) & 0xFFFFFFFF
        self.state = x
        return x

    def below(self, n: int) -> int:
        """Uniform integer in [0, n) without modulo bias (rejection sampling)."""
        if n <= 0:
            raise ValueError("n must be positive")
        limit = (1 << 32) - ((1 << 32) % n)
        while True:
            v = self.next_u32()
            if v < limit:
                return v % n
