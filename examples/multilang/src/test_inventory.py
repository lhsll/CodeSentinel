from inventory import Product, total_value


def test_total_value():
    assert total_value([Product("a", 2.5, 2), Product("b", 1.0, 3)]) == 8.0
