"""
state_manager.py
Tracks sync progress locally (last Kobo submission _id processed per
form+table) so the polling loop resumes correctly and never re-inserts a
submission twice, even across app restarts.
"""

import json
import os

STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sync_state.json")


def _load_all():
    if not os.path.exists(STATE_FILE):
        return {}
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            return {}


def _save_all(data):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def get_last_id(key: str):
    return _load_all().get(key, {}).get("last_id")


def set_last_id(key: str, last_id: int):
    data = _load_all()
    data.setdefault(key, {})["last_id"] = last_id
    _save_all(data)
