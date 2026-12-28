from cart import add_line


def test_each_customer_starts_with_a_new_cart():
    first = add_line('tea')
    second = add_line('bread')
    assert first == ['tea']
    assert second == ['bread']


def test_explicit_cart_keeps_existing_items():
    cart = ['paper']
    assert add_line('ink', cart) is cart
    assert cart == ['paper', 'ink']
