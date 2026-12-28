import json

from app import add_item, find_item, load_config
from calculator import Accumulator, make_multipliers, safe_divide


def test_add_item_returns_new_list():
    first = add_item("a")
    assert first == ["a"]


def test_find_item_first():
    assert find_item(["x", "y"], "first") == "x"


def test_load_config(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"timeout": 30}), encoding="utf-8")
    assert load_config(str(path)) == {"timeout": 30}


def test_safe_divide():
    assert safe_divide(10, 2) == 5
    assert safe_divide(1, 0) is None


def test_accumulator_average():
    acc = Accumulator()
    acc.add(2)
    acc.add(4)
    assert acc.average([2, 4]) == 3


def test_make_multipliers():
    funcs = make_multipliers([2, 3])
    assert [f(10) for f in funcs] == [20, 30]
