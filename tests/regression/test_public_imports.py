"""Keep both public entry points importable without eager composition cycles."""

import pytest


def test_public_entry_points():
    from codesentinel import api, cli
    from codesentinel.api import create_app
    from codesentinel.api.app import create_app as factory
    from codesentinel.cli import app
    from codesentinel.cli.main import app as commands

    assert factory is create_app
    assert commands is app
    for package in (cli, api):
        with pytest.raises(AttributeError, match="absent_attribute"):
            _ = package.absent_attribute
