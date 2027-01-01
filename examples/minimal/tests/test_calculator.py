"""Standalone sample test runner for examples/minimal."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.calculator import add, divide, multiply, subtract


def test_add_sub() -> None:
    assert add(2, 3) == 5, f"expected 5, got {add(2, 3)}"
    assert add(-4, 4) == 0, f"expected 0, got {add(-4, 4)}"
    assert subtract(10, 4) == 6, f"expected 6, got {subtract(10, 4)}"


def test_mul_div() -> None:
    assert multiply(6, 7) == 42, f"expected 42, got {multiply(6, 7)}"
    assert divide(9, 3) == 3.0, f"expected 3.0, got {divide(9, 3)}"
    try:
        divide(1, 0)
    except ValueError:
        return
    raise AssertionError("expected ValueError for division by zero")


def test_hw_probe() -> None:
    assert add(1, 1) == 2


CASES = {
    "add_sub": test_add_sub,
    "mul_div": test_mul_div,
    "hw_probe": test_hw_probe,
}


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in CASES:
        print(f"usage: test_calculator.py <{'|'.join(sorted(CASES))}>", file=sys.stderr)
        return 2
    name = argv[1]
    try:
        CASES[name]()
    except AssertionError as exc:
        print(f"FAIL {name}: {exc}", file=sys.stderr)
        return 1
    print(f"PASS {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
