"""
main.py
Kobo -> SQL Server ETL desktop app.

Workflow (mirrors the DeviceMagic-to-SQL tool this was modeled on):
  1. Enter your Kobo server URL, API token, and form (asset) UID.
  2. Enter your SQL Server connection details and the table name to create.
  3. Click "Generate SQL syntax" - the form schema is pulled from Kobo and a
     CREATE TABLE script is generated and shown below for you to review,
     copy, or run directly.
  4. Click "Initiate mapping process" - the app creates the table (if it
     doesn't already exist) and starts polling Kobo every N seconds for new
     submissions, inserting each one into SQL Server. Click "Stop mapping
     process" to pause it. Progress is logged at the bottom and survives
     app restarts (it remembers the last submission it synced).

Run with:  python main.py
Requires:  pip install -r requirements.txt
           the "ODBC Driver 17 for SQL Server" installed on this machine
"""

import queue
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import json
import os

from kobo_client import KoboClient, KoboClientError
from sql_generator import build_schema, generate_create_table_sql, child_table_name
import db
import state_manager

CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app_config.json")


class KoboSqlApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Kobo SQL - ETL Bridge")
        self.geometry("760x760")
        self.minsize(700, 650)

        self.schema = None          # built by build_schema() once fetched
        self.fields = None          # raw field list from Kobo
        self.log_queue = queue.Queue()
        self.stop_event = threading.Event()
        self.sync_thread = None
        self.is_running = False

        self._build_ui()
        self._load_config()
        self.after(300, self._drain_log_queue)

    # ---------------------------------------------------------------- UI ---
    def _build_ui(self):
        pad = {"padx": 10, "pady": 4}
        notebook_frame = ttk.Frame(self)
        notebook_frame.pack(fill="both", expand=True, padx=10, pady=10)

        # ---- Kobo connection ----
        kobo_box = ttk.LabelFrame(notebook_frame, text="Kobo connection")
        kobo_box.pack(fill="x", **pad)

        self.kobo_url = self._labeled_entry(kobo_box, "Kobo server URL:", "https://kf.kobotoolbox.org")
        self.kobo_token = self._labeled_entry(kobo_box, "API token:", "", show="*")
        self.kobo_asset = self._labeled_entry(kobo_box, "Form (asset) UID:", "a1B2c3D4e5F6g7H8i9J0k1")

        # ---- SQL Server connection ----
        sql_box = ttk.LabelFrame(notebook_frame, text="SQL Server connection")
        sql_box.pack(fill="x", **pad)

        self.sql_server = self._labeled_entry(sql_box, "Server:", "localhost\\SQLEXPRESS")
        self.sql_database = self._labeled_entry(sql_box, "Database:", "db_name")
        self.sql_table = self._labeled_entry(sql_box, "Table name:", "kobo_form_data")

        auth_row = ttk.Frame(sql_box)
        auth_row.pack(fill="x", padx=10, pady=2)
        ttk.Label(auth_row, text="Authentication:").pack(side="left")
        self.auth_mode = tk.StringVar(value="trusted")
        ttk.Radiobutton(auth_row, text="Windows (trusted)", variable=self.auth_mode,
                         value="trusted", command=self._toggle_sql_auth).pack(side="left", padx=6)
        ttk.Radiobutton(auth_row, text="SQL login", variable=self.auth_mode,
                         value="sql", command=self._toggle_sql_auth).pack(side="left", padx=6)

        self.sql_user, self.sql_user_entry = self._labeled_entry(sql_box, "SQL username:", "", keep_widget=True)
        self.sql_pass, self.sql_pass_entry = self._labeled_entry(sql_box, "SQL password:", "", show="*",
                                                                  keep_widget=True)
        self._toggle_sql_auth()

        self.use_labels = tk.BooleanVar(value=False)
        ttk.Checkbutton(sql_box, text="Use question labels (not variable names) as column names",
                         variable=self.use_labels).pack(anchor="w", padx=10, pady=(2, 6))

        poll_row = ttk.Frame(sql_box)
        poll_row.pack(fill="x", padx=10, pady=(0, 6))
        ttk.Label(poll_row, text="Poll interval (seconds):").pack(side="left")
        self.poll_interval = tk.StringVar(value="120")
        ttk.Entry(poll_row, textvariable=self.poll_interval, width=8).pack(side="left", padx=6)

        # ---- Action buttons ----
        btn_row = ttk.Frame(notebook_frame)
        btn_row.pack(fill="x", **pad)
        ttk.Button(btn_row, text="Generate SQL syntax", command=self.on_generate_sql).pack(side="left", padx=4)
        self.start_btn = ttk.Button(btn_row, text="Initiate mapping process", command=self.on_start_mapping)
        self.start_btn.pack(side="left", padx=4)
        self.stop_btn = ttk.Button(btn_row, text="Stop mapping process", command=self.on_stop_mapping,
                                    state="disabled")
        self.stop_btn.pack(side="left", padx=4)
        ttk.Button(btn_row, text="Save SQL as .sql file", command=self.on_save_sql).pack(side="left", padx=4)

        # ---- Generated SQL (notepad-style) ----
        sql_label_row = ttk.Frame(notebook_frame)
        sql_label_row.pack(fill="x", padx=10)
        ttk.Label(sql_label_row, text="Generated SQL (review, copy, or run manually in SSMS):").pack(anchor="w")

        self.sql_text = tk.Text(notebook_frame, height=14, wrap="none")
        self.sql_text.pack(fill="both", expand=True, padx=10, pady=(2, 8))

        # ---- Log / status ----
        ttk.Label(notebook_frame, text="Sync log:").pack(anchor="w", padx=10)
        self.log_text = tk.Text(notebook_frame, height=8, wrap="word", state="disabled", background="#111",
                                 foreground="#ddd")
        self.log_text.pack(fill="both", expand=True, padx=10, pady=(2, 10))

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _labeled_entry(self, parent, label, default, show=None, keep_widget=False):
        row = ttk.Frame(parent)
        row.pack(fill="x", padx=10, pady=2)
        ttk.Label(row, text=label, width=20).pack(side="left")
        var = tk.StringVar(value=default)
        entry = ttk.Entry(row, textvariable=var, show=show or "")
        entry.pack(side="left", fill="x", expand=True)
        if keep_widget:
            return var, entry
        return var

    def _toggle_sql_auth(self):
        """Windows (trusted) auth needs no username/password - disable and clear
        those fields so a stray value can't accidentally get used. Switching to
        SQL login re-enables them for typing."""
        if self.auth_mode.get() == "trusted":
            self.sql_user.set("")
            self.sql_pass.set("")
            self.sql_user_entry.config(state="disabled")
            self.sql_pass_entry.config(state="disabled")
        else:
            self.sql_user_entry.config(state="normal")
            self.sql_pass_entry.config(state="normal")

    # ------------------------------------------------------------- logging ---
    def log(self, msg):
        self.log_queue.put(f"[{time.strftime('%H:%M:%S')}] {msg}")

    def _drain_log_queue(self):
        while not self.log_queue.empty():
            msg = self.log_queue.get_nowait()
            self.log_text.configure(state="normal")
            self.log_text.insert("end", msg + "\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        self.after(300, self._drain_log_queue)

    # -------------------------------------------------------------- config ---
    def _load_config(self):
        if not os.path.exists(CONFIG_FILE):
            return
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except (json.JSONDecodeError, OSError):
            return
        self.kobo_url.set(cfg.get("kobo_url", self.kobo_url.get()))
        self.kobo_asset.set(cfg.get("kobo_asset", self.kobo_asset.get()))
        self.sql_server.set(cfg.get("sql_server", self.sql_server.get()))
        self.sql_database.set(cfg.get("sql_database", self.sql_database.get()))
        self.sql_table.set(cfg.get("sql_table", self.sql_table.get()))
        self.auth_mode.set(cfg.get("auth_mode", self.auth_mode.get()))
        self.poll_interval.set(cfg.get("poll_interval", self.poll_interval.get()))
        # NOTE: API token / SQL password are intentionally NOT persisted for security.

    def _save_config(self):
        cfg = {
            "kobo_url": self.kobo_url.get(),
            "kobo_asset": self.kobo_asset.get(),
            "sql_server": self.sql_server.get(),
            "sql_database": self.sql_database.get(),
            "sql_table": self.sql_table.get(),
            "auth_mode": self.auth_mode.get(),
            "poll_interval": self.poll_interval.get(),
        }
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2)
        except OSError:
            pass

    # ------------------------------------------------------------ actions ---
    def _make_kobo_client(self):
        return KoboClient(self.kobo_url.get().strip(), self.kobo_token.get().strip(),
                           self.kobo_asset.get().strip())

    def on_generate_sql(self):
        self._save_config()
        try:
            client = self._make_kobo_client()
            self.log("Fetching form schema from Kobo...")
            self.fields = client.get_form_schema()
            self.schema = build_schema(self.fields, use_labels=self.use_labels.get())
            sql_text = generate_create_table_sql(self.sql_table.get().strip(), self.schema)
            self.sql_text.delete("1.0", "end")
            self.sql_text.insert("1.0", sql_text)
            self.log(f"Schema fetched: {len(self.fields)} fields "
                      f"({len(self.schema['repeats'])} repeat group(s)). SQL generated below.")
        except KoboClientError as e:
            messagebox.showerror("Kobo error", str(e))
            self.log(f"ERROR: {e}")
        except Exception as e:
            messagebox.showerror("Unexpected error", str(e))
            self.log(f"ERROR: {e}")

    def on_save_sql(self):
        content = self.sql_text.get("1.0", "end").strip()
        if not content:
            messagebox.showinfo("Nothing to save", "Generate the SQL first.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".sql",
                                             filetypes=[("SQL files", "*.sql")],
                                             initialfile=f"{self.sql_table.get().strip()}.sql")
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            self.log(f"SQL saved to {path}")

    def _get_db_connection(self):
        return db.get_connection(
            server=self.sql_server.get().strip(),
            database=self.sql_database.get().strip(),
            auth_mode=self.auth_mode.get(),
            username=self.sql_user.get().strip() or None,
            password=self.sql_pass.get() or None,
        )

    def on_start_mapping(self):
        if self.is_running:
            return
        if self.schema is None:
            messagebox.showwarning("Generate SQL first",
                                    "Click 'Generate SQL syntax' first so the app knows the form structure.")
            return
        try:
            interval = int(self.poll_interval.get())
            if interval < 5:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid interval", "Poll interval must be a whole number of seconds (>= 5).")
            return

        self._save_config()
        self.stop_event.clear()
        self.is_running = True
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.sync_thread = threading.Thread(target=self._sync_loop, args=(interval,), daemon=True)
        self.sync_thread.start()
        self.log("Mapping process started.")

    def on_stop_mapping(self):
        self.stop_event.set()
        self.is_running = False
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.log("Mapping process stopping (will finish the current cycle)...")

    def _on_close(self):
        self.stop_event.set()
        self.destroy()

    # ------------------------------------------------------------ sync loop ---
    def _sync_loop(self, interval):
        table_name = self.sql_table.get().strip()
        state_key = f"{self.kobo_asset.get().strip()}::{table_name}"

        try:
            conn = self._get_db_connection()
        except db.DBError as e:
            self.log(f"ERROR: {e}")
            self._stop_from_thread()
            return

        # Ensure the table(s) exist
        try:
            create_sql = generate_create_table_sql(table_name, self.schema)
            db.execute_script(conn, create_sql)
            self.log("Table(s) verified/created in SQL Server.")
        except db.DBError as e:
            self.log(f"ERROR creating table: {e}")
            self._stop_from_thread()
            return

        client = self._make_kobo_client()

        while not self.stop_event.is_set():
            try:
                last_id = state_manager.get_last_id(state_key)
                self.log(f"Checking for new submissions (last synced _id={last_id})...")
                submissions = client.get_new_submissions(since_id=last_id)

                if not submissions:
                    self.log("No new submissions.")
                else:
                    inserted = 0
                    max_id = last_id or 0
                    for sub in submissions:
                        ok = db.insert_main_row(conn, table_name, self.schema["main"], sub)
                        if ok:
                            inserted += 1
                            for group_name, group_schema in self.schema["repeats"].items():
                                child = child_table_name(table_name, group_name)
                                db.insert_repeat_rows(conn, child, group_schema, sub.get("_id"),
                                                       group_name, sub)
                        max_id = max(max_id, sub.get("_id", max_id))
                    state_manager.set_last_id(state_key, max_id)
                    self.log(f"Inserted {inserted} new submission(s). Last synced _id is now {max_id}.")

            except KoboClientError as e:
                self.log(f"ERROR (Kobo): {e}")
            except db.DBError as e:
                self.log(f"ERROR (SQL Server): {e}")
            except Exception as e:
                self.log(f"ERROR (unexpected): {e}")

            # Sleep in small increments so Stop is responsive
            for _ in range(interval):
                if self.stop_event.is_set():
                    break
                time.sleep(1)

        try:
            conn.close()
        except Exception:
            pass
        self._stop_from_thread()
        self.log("Mapping process stopped.")

    def _stop_from_thread(self):
        self.is_running = False
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")


if __name__ == "__main__":
    app = KoboSqlApp()
    app.mainloop()
