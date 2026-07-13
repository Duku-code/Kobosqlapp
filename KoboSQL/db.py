"""
db.py
SQL Server connectivity: running the generated CREATE TABLE script and
inserting Kobo submission rows. Requires pyodbc + "ODBC Driver 17/18 for
SQL Server" installed on the machine running this app.
"""

import pyodbc


class DBError(Exception):
    pass


def get_connection(server, database, auth_mode="trusted", username=None, password=None,
                    driver="ODBC Driver 17 for SQL Server"):
    """auth_mode: "trusted" (Windows auth) or "sql" (SQL Server login)."""
    if auth_mode == "trusted":
        conn_str = f"DRIVER={{{driver}}};SERVER={server};DATABASE={database};Trusted_Connection=yes;"
    else:
        conn_str = f"DRIVER={{{driver}}};SERVER={server};DATABASE={database};UID={username};PWD={password};"
    try:
        return pyodbc.connect(conn_str, timeout=15)
    except pyodbc.Error as e:
        raise DBError(f"Could not connect to SQL Server: {e}")


def execute_script(conn, sql_text):
    """Runs the (possibly multi-statement) CREATE TABLE script generated earlier."""
    cursor = conn.cursor()
    try:
        cursor.execute(sql_text)
        conn.commit()
    except pyodbc.Error as e:
        conn.rollback()
        raise DBError(f"Error running SQL: {e}")
    finally:
        cursor.close()


def _coerce_value(field_type, value):
    if value is None or value == "":
        return None
    if field_type == "integer":
        try:
            return int(value)
        except (ValueError, TypeError):
            return None
    if field_type in ("decimal", "range"):
        try:
            return float(value)
        except (ValueError, TypeError):
            return None
    return str(value)


def _lookup_value(submission, field_name):
    """Kobo flattens grouped (non-repeat) fields as 'group/field' keys; try both forms."""
    if field_name in submission:
        return submission[field_name]
    for key, value in submission.items():
        if key.endswith(f"/{field_name}"):
            return value
    return None


def insert_main_row(conn, table_name, schema_main, submission):
    """Inserts one row into the main table for a single Kobo submission.
    Returns False (and rolls back) if the _id already exists - keeps the sync idempotent."""
    validation = submission.get("_validation_status")
    validation_label = validation.get("label") if isinstance(validation, dict) else None

    columns = ["_id", "_uuid", "_submission_time", "_submitted_by", "_validation_status"]
    values = [
        submission.get("_id"),
        submission.get("_uuid"),
        submission.get("_submission_time"),
        submission.get("_submitted_by"),
        validation_label,
    ]

    for f in schema_main["fields"]:
        col = schema_main["columns"][f["name"]]
        columns.append(col)
        values.append(_coerce_value(f["type"], _lookup_value(submission, f["name"])))

    placeholders = ", ".join("?" for _ in columns)
    col_list = ", ".join(f"[{c}]" for c in columns)
    sql = f"INSERT INTO dbo.[{table_name}] ({col_list}) VALUES ({placeholders})"

    cursor = conn.cursor()
    try:
        cursor.execute(sql, values)
    except pyodbc.IntegrityError:
        conn.rollback()
        return False
    else:
        conn.commit()
        return True
    finally:
        cursor.close()


def insert_repeat_rows(conn, child_table, group_schema, parent_id, repeat_group_name, submission):
    """Inserts all repeat-group instances for one submission into the child table."""
    instances = _lookup_value(submission, repeat_group_name)
    if not instances or not isinstance(instances, list):
        return 0

    inserted = 0
    cursor = conn.cursor()
    for instance in instances:
        columns = ["_parent_id"]
        values = [parent_id]
        for f in group_schema["fields"]:
            col = group_schema["columns"][f["name"]]
            raw = instance.get(f["name"]) or instance.get(f"{repeat_group_name}/{f['name']}")
            columns.append(col)
            values.append(_coerce_value(f["type"], raw))

        placeholders = ", ".join("?" for _ in columns)
        col_list = ", ".join(f"[{c}]" for c in columns)
        sql = f"INSERT INTO dbo.[{child_table}] ({col_list}) VALUES ({placeholders})"
        try:
            cursor.execute(sql, values)
            inserted += 1
        except pyodbc.Error:
            conn.rollback()
            continue
    conn.commit()
    cursor.close()
    return inserted
