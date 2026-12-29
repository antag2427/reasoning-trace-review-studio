import pytest

from app.checker_service import ArithmeticParser, check_step
from app.models import TraceStep


@pytest.mark.parametrize("text,expected", [
    ("7 - 2 = 5", "5"),
    ("7 − 2 = 5", "5"),
    ("2 + 0 = 2", "2"),
    ("3 - 3 = 0", "0"),
    ("0 * 8 = 0", "0"),
    ("-3 + 2 = -1", "-1"),
])
def test_equation(text, expected):
    results = check_step(TraceStep(id="s", content=text))
    assert any(r["status"] == "clear" and r["calculated_value"] == expected for r in results)


def test_signed_power():
    assert ArithmeticParser("-2^2").parse() == -4
    assert ArithmeticParser("(-2)^2").parse() == 4
    assert ArithmeticParser("2^-2").parse() == 0.25


def test_markup_counted_once():
    results = check_step(TraceStep(id="s", content="<<2+2=5>>5"))
    assert sum(r["status"] == "flagged" for r in results) == 1
