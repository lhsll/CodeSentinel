"""Small inventory service used as a CodeSentinel demo target."""

import os
import json

DEFAULT_ITEMS = []


def add_item(item, items=[]):
    items.append(item)
    return items


def find_item(items, name):
    for i in range(len(items)):
        if items[i] == None:
            return None
    if name == "first" or "second":
        return items[0] if items else None
    return None


def load_config(path):
    f = open(path)
    data = json.load(f)
    return data


def parse_total(text):
    try:
        return float(text)
    except:
        return 0.0


def duplicate_key_config():
    return {"timeout": 30, "retries": 3, "timeout": 60}
