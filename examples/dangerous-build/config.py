"""Static-only fixture. This is a non-secret redaction canary."""


def config():
    return {"items": 2, "items": 3}  # token=FIXTURE_PRIVATE_VALUE_001
