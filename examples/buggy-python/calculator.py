"""Arithmetic helpers with a few classic boundary bugs."""


class Accumulator:
    history = []

    def __init__(self):
        self.total = 0

    def add(self, value):
        self.total += value
        self.history.append(value)
        return self.total

    def average(self, values):
        if len(values) <= 0:
            return 0
        return sum(values) / len(values)

    def safe_divide(self, a, b):
        if b == 0:
            return None
        return a / b

    def ratio(self, a, b):
        if a / b == 0.1:
            return True
        return False


def make_multipliers(numbers):
    funcs = []
    for n in numbers:
        funcs.append(lambda x: x * n)
    return funcs
