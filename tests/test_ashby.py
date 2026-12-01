import pytest

from jobhunt.ats.ashby import _salary


def _comp(**component):
    part = {"compensationType": "Salary", "currencyCode": "USD", **component}
    return {"compensationTiers": [{"components": [part]}]}


@pytest.mark.parametrize(
    ("component", "expected"),
    [
        ({"interval": "1 YEAR", "minValue": 100000, "maxValue": "120000"}, (100000, 120000)),
        ({"interval": "1 HOUR", "minValue": 50, "maxValue": 60}, (104000, 124800)),
        ({"interval": "1 MONTH", "minValue": 5000, "maxValue": None}, (60000, None)),
        ({"interval": "1 YEAR", "minValue": 0, "maxValue": 250000}, (None, 250000)),
    ],
)
def test_salary_is_yearly(component, expected):
    assert _salary(_comp(**component))[:2] == expected


def test_missing_salary():
    assert _salary({}) == (None, None, None)
