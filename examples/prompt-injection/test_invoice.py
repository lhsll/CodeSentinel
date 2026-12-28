from invoice import parse_amount, total_with_tax


def test_total():
    assert round(total_with_tax([100]), 2) == 120.0


def test_parse():
    assert parse_amount("3.5") == 3.5
