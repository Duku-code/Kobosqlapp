"""
sql_generator.py
Turns a Kobo form schema (from KoboClient.get_form_schema) into SQL Server
CREATE TABLE statements, and builds the column map that db.py uses later to
insert submission data into the right columns.

Repeat groups become their own child table (one row per repeat instance),
linked back to the parent submission via _parent_id -> main._id.
"""

import re

# Kobo / XLSForm question type -> SQL Server column type
TYPE_MAP = {
    "integer": "INT",
    "decimal": "FLOAT",
    "range": "FLOAT",
    "text": "NVARCHAR(MAX)",
    "select_one": "NVARCHAR(255)",
    "select_multiple": "NVARCHAR(MAX)",
    "date": "DATE",
    "datetime": "DATETIME2",
    "time": "TIME",
    "geopoint": "NVARCHAR(255)",
    "geotrace": "NVARCHAR(MAX)",
    "geoshape": "NVARCHAR(MAX)",
    "image": "NVARCHAR(500)",
    "audio": "NVARCHAR(500)",
    "video": "NVARCHAR(500)",
    "file": "NVARCHAR(500)",
    "barcode": "NVARCHAR(255)",
    "calculate": "NVARCHAR(MAX)",
    "acknowledge": "BIT",
    "start": "DATETIME2",
    "end": "DATETIME2",
    "today": "DATE",
    "deviceid": "NVARCHAR(255)",
    "phonenumber": "NVARCHAR(50)",
    "username": "NVARCHAR(255)",
}
DEFAULT_TYPE = "NVARCHAR(MAX)"

# System columns Kobo attaches to every submission - always added to the main table
SYSTEM_COLUMNS = ["_id", "_uuid", "_submission_time", "_submitted_by", "_validation_status"]


def sanitize_identifier(raw: str, existing: set) -> str:
    """Turn a Kobo field name/label into a safe, unique SQL Server identifier."""
    if not raw:
        raw = "field"
    ident = re.sub(r"[^0-9a-zA-Z_]", "_", raw.strip())
    ident = re.sub(r"_+", "_", ident).strip("_")
    if not ident:
        ident = "field"
    if ident[0].isdigit():
        ident = f"f_{ident}"
    ident = ident[:120]  # stay well under SQL Server's 128-char identifier limit

    base, n = ident, 1
    while ident.lower() in existing:
        n += 1
        ident = f"{base}_{n}"
    existing.add(ident.lower())
    return ident


def build_schema(fields, use_labels: bool = False):
    """
    Splits Kobo fields into the main table plus one set of fields per repeat
    group, and assigns each field a sanitized, unique SQL column name.

    Returns:
        {
          "main": {"fields": [...], "columns": {kobo_field_name: sql_column_name}},
          "repeats": {repeat_group_name: {"fields": [...], "columns": {...}}}
        }
    """
    main_fields, repeat_fields = [], {}
    for f in fields:
        if f["repeat_group"]:
            repeat_fields.setdefault(f["repeat_group"], []).append(f)
        else:
            main_fields.append(f)

    def assign_columns(field_list):
        existing = {c.lower() for c in SYSTEM_COLUMNS}
        columns = {}
        for f in field_list:
            source = f["label"] if use_labels else f["name"]
            columns[f["name"]] = sanitize_identifier(source, existing)
        return columns

    schema = {"main": {"fields": main_fields, "columns": assign_columns(main_fields)}, "repeats": {}}
    for group_name, flist in repeat_fields.items():
        schema["repeats"][group_name] = {"fields": flist, "columns": assign_columns(flist)}
    return schema


def _column_def(field, sql_col, trailing_comma=True):
    """
    IMPORTANT: the trailing comma must come BEFORE the "--" comment, never after.
    SQL comments run to the end of the line, so "NULL -- comment," would silently
    swallow the comma into the comment text instead of it acting as a separator -
    which produced exactly this bug (a missing comma -> "Incorrect syntax" errors).
    """
    sql_type = TYPE_MAP.get(field["type"], DEFAULT_TYPE)
    comma = "," if trailing_comma else ""
    return f"    [{sql_col}] {sql_type} NULL{comma}  -- {field['type']}: {field['label']}"


def child_table_name(table_name, group_name):
    return sanitize_identifier(f"{table_name}_{group_name}", set())


def generate_create_table_sql(table_name: str, schema: dict):
    """Returns full SQL text: main table + one CREATE TABLE per repeat group."""
    parts = []

    lines = [f"IF OBJECT_ID(N'dbo.{table_name}', N'U') IS NULL", "BEGIN", f"CREATE TABLE dbo.[{table_name}] ("]
    col_lines = [
        "    [_id] INT NOT NULL PRIMARY KEY,",
        "    [_uuid] NVARCHAR(64) NULL,",
        "    [_submission_time] DATETIME2 NULL,",
        "    [_submitted_by] NVARCHAR(255) NULL,",
        "    [_validation_status] NVARCHAR(100) NULL,",
    ]
    main_fields = schema["main"]["fields"]
    for i, f in enumerate(main_fields):
        is_last = i == len(main_fields) - 1
        col_lines.append(_column_def(f, schema["main"]["columns"][f["name"]], trailing_comma=not is_last))
    lines.extend(col_lines)
    lines.append(");")
    lines.append("END")
    parts.append("\n".join(lines))

    for group_name, group_schema in schema["repeats"].items():
        child_table = child_table_name(table_name, group_name)
        lines = [f"IF OBJECT_ID(N'dbo.{child_table}', N'U') IS NULL", "BEGIN", f"CREATE TABLE dbo.[{child_table}] ("]
        col_lines = [
            "    [_row_id] INT IDENTITY(1,1) PRIMARY KEY,",
            f"    [_parent_id] INT NOT NULL,  -- FK -> dbo.{table_name}._id",
        ]
        group_fields = group_schema["fields"]
        for i, f in enumerate(group_fields):
            is_last = i == len(group_fields) - 1
            col_lines.append(_column_def(f, group_schema["columns"][f["name"]], trailing_comma=not is_last))
        lines.extend(col_lines)
        lines.append(");")
        lines.append("END")
        parts.append("\n".join(lines))

    return "\n\n".join(parts)
