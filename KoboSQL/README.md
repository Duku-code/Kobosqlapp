# Kobo SQL — ETL Bridge

A desktop app that does for **KoboToolbox** what the DeviceMagic-to-SQL tool
does for DeviceMagic forms:

1. Reads a Kobo form's structure straight from the Kobo API.
2. Auto-generates the `CREATE TABLE` SQL Server script from the form's
   questions (one column per question, correctly typed; repeat groups become
   linked child tables).
3. Shows you that SQL to review/copy/run, exactly like a notepad.
4. On "Initiate mapping process", creates the table(s) if needed and then
   **polls Kobo every N seconds** for new submissions, inserting each one
   into SQL Server automatically — a real ETL pipeline, not a one-off import.

It remembers the last submission it synced (in `sync_state.json`), so you can
close and reopen the app, or restart your PC, without re-importing or
duplicating data.

## 1. Install

Requires Python 3.9+ and the Microsoft ODBC Driver for SQL Server.

```bash
pip install -r requirements.txt
```

Install "ODBC Driver 17 for SQL Server" (or 18) if you don't already have it —
search "ODBC Driver for SQL Server download" on Microsoft's site for your OS.
If you have Driver 18 instead of 17, change the `driver=` default in `db.py`
line in `get_connection`, or just note it — future version will expose it as
a GUI field if you need both.

## 2. Get your Kobo credentials

- **API token**: in the Kobo web UI, click your account icon → **Account
  Settings** → **Security** → copy your **API token**.
- **Form (asset) UID**: open your form in Kobo, go to its API section (or
  look at the URL when viewing form data) — it's the `a...` style ID that
  appears after `/api/v2/assets/` in any of that form's API URLs.
- **Server URL**: `https://kf.kobotoolbox.org` for the public server, or your
  organization's own Kobo deployment URL (e.g. an ICRC/self-hosted instance).

## 3. Run it

```bash
python main.py
```

Fill in:
- Kobo server URL, API token, form UID
- SQL Server name, database, table name, and authentication (Windows or SQL
  login)
- Optionally check "use question labels as column names" if you'd rather the
  columns read like `Farmer_name` instead of the XLSForm variable name
  `farmer_name`. Variable names are the safer default — labels can contain
  characters that get stripped, can be duplicated, and can change if someone
  edits the form later, silently breaking the mapping.

Then:
1. **Generate SQL syntax** — fetches the form schema and displays the
   generated `CREATE TABLE` script. Review it (or hand it to a DBA), tweak
   types if needed, and optionally **Save SQL as .sql file**.
2. **Initiate mapping process** — creates the table(s) automatically (it's
   safe to click even if you already ran the SQL yourself; it checks first)
   and starts the polling loop. Progress appears in the log pane at the
   bottom.
3. **Stop mapping process** — pauses polling. Restarting later resumes from
   the last submission synced, no duplicates.

## How repeat groups are handled

A Kobo "repeat" question group (e.g. "list every crop the farmer grows")
becomes its own SQL table, named `<table>_<group name>`, with a `_parent_id`
column pointing back to the main table's `_id`. This avoids flattening
multi-row data into a single column and keeps the data queryable with normal
SQL joins.

## Notes on credentials & security

- The Kobo API token and SQL password are **not** saved to disk — you'll
  re-enter them each time you open the app. Everything else (server names,
  table name, poll interval) is remembered in `app_config.json` for
  convenience.
- `sync_state.json` only stores the last synced submission ID per
  form+table — no submission content.

## Extending this

This is a working MVP built for a single form → single table mapping. Natural
next steps if you want to scale it up:
- Multiple forms running concurrently (one polling thread per form).
- A "field type override" panel, in case you want a question forced to a
  different SQL type than the automatic mapping picks.
- Swap the local polling loop for a proper scheduled service (Windows Task
  Scheduler running a headless/CLI version of the sync loop) if you don't
  want to keep this GUI window open continuously.
- Kobo does support "REST Services" webhooks that push each submission to a
  URL in real time, which would remove polling delay entirely — that would
  mean standing up a small web server (e.g. Flask) to receive the webhook
  POSTs instead of this desktop app; happy to build that variant too if
  useful.
