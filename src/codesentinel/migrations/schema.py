"""Dialect-neutral schema descriptions used for legacy-schema verification.

The frozen initial migration is the source of truth for what an old
``Base.metadata.create_all()`` database looks like.  These helpers turn both
SQLAlchemy metadata and a live database (SQLite or PostgreSQL) into the same
small, comparable structure so a legacy database can be verified exactly
before it is stamped with the initial Alembic revision.
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from sqlalchemy.sql.schema import MetaData, Table
from sqlalchemy.sql.sqltypes import JSON, TypeEngine

TableDescription = dict[str, Any]

_IGNORED_TABLE_PREFIXES = ("sqlite_",)


def _type_signature(type_: TypeEngine[Any]) -> str:
    """Map dialect-specific reflected types onto one logical signature."""
    if isinstance(type_, sa.Boolean):
        return "boolean"
    if isinstance(type_, JSON):
        return "json"
    if isinstance(type_, sa.DateTime):
        return "datetime"
    if isinstance(type_, sa.Float):
        return "float"
    if isinstance(type_, sa.Integer):
        return "integer"
    if isinstance(type_, sa.Text):
        return "text"
    if isinstance(type_, sa.String):
        return f"string({type_.length})"
    if isinstance(type_, sa.Numeric):
        return "numeric"
    if isinstance(type_, sa.LargeBinary):
        return "binary"
    return f"other({type_.__class__.__name__})"


def _describe_metadata_table(table: Table) -> TableDescription:
    columns: dict[str, tuple[str, bool, bool]] = {
        column.name: (_type_signature(column.type), bool(column.nullable), bool(column.primary_key))
        for column in table.columns
    }
    primary_key = tuple(column.name for column in table.primary_key.columns)
    unique_constraints = tuple(
        sorted(
            tuple(column.name for column in constraint.columns)
            for constraint in table.constraints
            if isinstance(constraint, sa.UniqueConstraint)
            and not isinstance(constraint, sa.PrimaryKeyConstraint)
        )
    )
    indexes: dict[str, tuple[tuple[str, ...], bool]] = {
        (index.name or ""): (tuple(column.name for column in index.columns), bool(index.unique))
        for index in table.indexes
    }
    foreign_keys: list[tuple[tuple[str, ...], str, tuple[str, ...], str]] = []
    for constraint in table.foreign_key_constraints:
        elements = list(constraint.elements)
        local_columns = tuple(element.parent.name for element in elements)
        referred_table = elements[0].column.table.name if elements else ""
        referred_columns = tuple(element.column.name for element in elements)
        ondelete = str(constraint.ondelete or "NO ACTION").upper()
        foreign_keys.append((local_columns, referred_table, referred_columns, ondelete))
    return {
        "columns": columns,
        "primary_key": primary_key,
        "unique_constraints": unique_constraints,
        "indexes": indexes,
        "foreign_keys": tuple(sorted(foreign_keys)),
    }


def describe_metadata(metadata: MetaData) -> dict[str, TableDescription]:
    """Describe the expected schema of every table in ``metadata``."""
    return {
        name: _describe_metadata_table(table)
        for name, table in sorted(metadata.tables.items(), key=lambda item: item[0])
    }


def describe_connection(
    connection: Connection, *, ignore_tables: frozenset[str] = frozenset({"alembic_version"})
) -> dict[str, TableDescription]:
    """Describe the live schema using SQLAlchemy reflection."""
    inspector = sa.inspect(connection)
    descriptions: dict[str, TableDescription] = {}
    for table_name in sorted(inspector.get_table_names()):
        if table_name in ignore_tables or table_name.startswith(_IGNORED_TABLE_PREFIXES):
            continue
        pk_info = inspector.get_pk_constraint(table_name) or {}
        primary_key = tuple(str(name) for name in (pk_info.get("constrained_columns") or []))
        pk_columns = set(primary_key)
        columns: dict[str, tuple[str, bool, bool]] = {}
        for column in inspector.get_columns(table_name):
            name = str(column["name"])
            raw_type = column["type"]
            signature = (
                _type_signature(raw_type)
                if isinstance(raw_type, TypeEngine)
                else f"other({raw_type!r})"
            )
            columns[name] = (
                signature,
                bool(column.get("nullable", True)),
                name in pk_columns,
            )
        unique_constraints = tuple(
            sorted(
                tuple(str(name) for name in (constraint.get("column_names") or []))
                for constraint in inspector.get_unique_constraints(table_name)
            )
        )
        indexes: dict[str, tuple[tuple[str, ...], bool]] = {}
        for index in inspector.get_indexes(table_name):
            # PostgreSQL reports indexes that back UNIQUE constraints; those
            # are represented by ``unique_constraints`` above.
            if index.get("duplicates_constraint"):
                continue
            index_name = str(index.get("name") or "")
            index_columns = tuple(
                str(name) for name in (index.get("column_names") or []) if name is not None
            )
            indexes[index_name] = (index_columns, bool(index.get("unique")))
        foreign_keys: list[tuple[tuple[str, ...], str, tuple[str, ...], str]] = []
        for fk in inspector.get_foreign_keys(table_name):
            options = fk.get("options") or {}
            ondelete = str(options.get("ondelete") or fk.get("ondelete") or "NO ACTION").upper()
            foreign_keys.append(
                (
                    tuple(str(name) for name in (fk.get("constrained_columns") or [])),
                    str(fk.get("referred_table") or ""),
                    tuple(str(name) for name in (fk.get("referred_columns") or [])),
                    ondelete,
                )
            )
        descriptions[table_name] = {
            "columns": columns,
            "primary_key": primary_key,
            "unique_constraints": unique_constraints,
            "indexes": indexes,
            "foreign_keys": tuple(sorted(foreign_keys)),
        }
    return descriptions


def describe_schema_differences(
    expected: dict[str, TableDescription], actual: dict[str, TableDescription]
) -> list[str]:
    """Return human-readable differences between two schema descriptions."""
    differences: list[str] = []
    expected_tables = set(expected)
    actual_tables = set(actual)
    for missing in sorted(expected_tables - actual_tables):
        differences.append(f"missing table {missing!r}")
    for extra in sorted(actual_tables - expected_tables):
        differences.append(f"unexpected table {extra!r}")
    for table_name in sorted(expected_tables & actual_tables):
        expected_table = expected[table_name]
        actual_table = actual[table_name]
        expected_columns = expected_table["columns"]
        actual_columns = actual_table["columns"]
        for missing in sorted(set(expected_columns) - set(actual_columns)):
            differences.append(f"table {table_name!r}: missing column {missing!r}")
        for extra in sorted(set(actual_columns) - set(expected_columns)):
            differences.append(f"table {table_name!r}: unexpected column {extra!r}")
        for column_name in sorted(set(expected_columns) & set(actual_columns)):
            if expected_columns[column_name] != actual_columns[column_name]:
                differences.append(
                    f"table {table_name!r} column {column_name!r}: expected "
                    f"{expected_columns[column_name]!r}, found {actual_columns[column_name]!r}"
                )
        if expected_table["primary_key"] != actual_table["primary_key"]:
            differences.append(
                f"table {table_name!r}: primary key expected "
                f"{expected_table['primary_key']!r}, found {actual_table['primary_key']!r}"
            )
        if expected_table["unique_constraints"] != actual_table["unique_constraints"]:
            differences.append(
                f"table {table_name!r}: unique constraints expected "
                f"{expected_table['unique_constraints']!r}, found {actual_table['unique_constraints']!r}"
            )
        if expected_table["indexes"] != actual_table["indexes"]:
            differences.append(
                f"table {table_name!r}: indexes expected "
                f"{expected_table['indexes']!r}, found {actual_table['indexes']!r}"
            )
        if expected_table["foreign_keys"] != actual_table["foreign_keys"]:
            differences.append(
                f"table {table_name!r}: foreign keys expected "
                f"{expected_table['foreign_keys']!r}, found {actual_table['foreign_keys']!r}"
            )
    return differences


def format_schema_differences(differences: list[str], *, limit: int = 8) -> str:
    """Format a bounded list of differences for an error message."""
    if not differences:
        return "none"
    shown = "; ".join(differences[:limit])
    remaining = len(differences) - limit
    if remaining > 0:
        shown += f"; ... ({remaining} more)"
    return shown


__all__ = [
    "TableDescription",
    "describe_connection",
    "describe_metadata",
    "describe_schema_differences",
    "format_schema_differences",
]
