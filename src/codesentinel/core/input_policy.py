"""Default exclusions shared across inventory, snapshots and sandbox transfer."""

_SENSITIVE_NAMES = frozenset(
    {
        ".env",
        ".npmrc",
        ".netrc",
        ".git-credentials",
        ".htpasswd",
        ".pypirc",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
    }
)
_SENSITIVE_PREFIXES = (".env.",)
_SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore")


def exclude_local_file(name: str) -> bool:
    lowered = name.lower()
    return (
        lowered in _SENSITIVE_NAMES
        or lowered.startswith(_SENSITIVE_PREFIXES)
        or lowered.endswith(_SENSITIVE_SUFFIXES)
    )
