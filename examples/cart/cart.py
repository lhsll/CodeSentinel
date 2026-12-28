"""Teaching example: independent orders should not share their line items."""


def add_line(item, cart=[]):
    cart.append(item)
    return cart
