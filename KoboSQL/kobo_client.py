"""
kobo_client.py
All communication with the KoboToolbox REST API (v2):
 - Fetching a form's (asset's) schema (questions, types, labels, groups/repeats)
 - Fetching new submissions since a given _id, for incremental sync

Kobo API docs: https://support.kobotoolbox.org/api.html
"""

import json
import requests


class KoboClientError(Exception):
    pass


class KoboClient:
    def __init__(self, base_url: str, api_token: str, asset_uid: str, timeout: int = 30):
        """
        base_url: e.g. "https://kf.kobotoolbox.org" or your organization's Kobo deployment
                  root (no need to add /api/v2/, it's appended automatically).
        api_token: Kobo API token - found in the Kobo web UI under
                   Account Settings -> Security -> API key.
        asset_uid: the form's asset UID (the "a..." style id after /api/v2/assets/
                   in the form's API URL, also shown in the form's "Embed" /
                   API section in the Kobo UI).
        """
        self.base_url = base_url.rstrip("/")
        self.api_token = api_token
        self.asset_uid = asset_uid
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Token {api_token}",
            "Accept": "application/json",
        })

    def _api(self, path: str) -> str:
        return f"{self.base_url}/api/v2{path}"

    def test_connection(self):
        """Fetches the asset detail. Raises KoboClientError on bad token/uid/url."""
        url = self._api(f"/assets/{self.asset_uid}/")
        try:
            resp = self.session.get(url, timeout=self.timeout)
        except requests.exceptions.RequestException as e:
            raise KoboClientError(f"Could not reach Kobo server: {e}")

        if resp.status_code == 401:
            raise KoboClientError("Kobo API rejected the token (401 Unauthorized). Check your API token.")
        if resp.status_code == 404:
            raise KoboClientError("Form not found (404). Check the base URL and asset UID.")
        if resp.status_code >= 400:
            raise KoboClientError(f"Kobo API error {resp.status_code}: {resp.text[:300]}")
        return resp.json()

    def get_form_schema(self):
        """
        Returns a flat list of dicts describing each question in the form:
          {"name": "farmer_name", "label": "Farmer name", "type": "text", "repeat_group": None}
        Fields inside a repeat group get repeat_group set to that group's name, so the
        caller can put them in a separate child table.
        """
        asset = self.test_connection()
        content = asset.get("content", {})
        survey = content.get("survey", [])

        fields = []
        group_stack = []  # tracks nested begin_group / begin_repeat blocks

        for row in survey:
            row_type = row.get("type", "")
            name = row.get("name") or row.get("$autoname")
            label = self._extract_label(row)

            if row_type in ("begin_group", "begin_repeat"):
                group_stack.append({"name": name, "is_repeat": row_type == "begin_repeat"})
                continue
            if row_type in ("end_group", "end_repeat"):
                if group_stack:
                    group_stack.pop()
                continue
            if row_type == "note":
                continue  # display-only, carries no data
            if not name:
                continue

            repeat_group = None
            for g in group_stack:
                if g["is_repeat"]:
                    repeat_group = g["name"]

            fields.append({
                "name": name,
                "label": label or name,
                "type": row_type,
                "repeat_group": repeat_group,
            })

        return fields

    @staticmethod
    def _extract_label(row):
        label = row.get("label")
        if isinstance(label, list):
            return label[0] if label else None
        return label

    def get_new_submissions(self, since_id=None, page_size: int = 1000):
        """
        Fetch submissions with _id > since_id, ascending, paginated.
        since_id=None fetches every submission that currently exists (first sync).
        Returns a list of raw Kobo submission dicts.
        """
        url = self._api(f"/assets/{self.asset_uid}/data/")
        all_results = []
        start = 0
        query = {"_id": {"$gt": since_id}} if since_id is not None else {}

        while True:
            params = {"sort": '{"_id": 1}', "limit": page_size, "start": start}
            if query:
                params["query"] = json.dumps(query)

            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
            except requests.exceptions.RequestException as e:
                raise KoboClientError(f"Could not reach Kobo server: {e}")

            if resp.status_code == 401:
                raise KoboClientError("Kobo API rejected the token while fetching submissions.")
            if resp.status_code >= 400:
                raise KoboClientError(f"Kobo API error {resp.status_code}: {resp.text[:300]}")

            payload = resp.json()
            results = payload.get("results", [])
            all_results.extend(results)

            if len(results) < page_size:
                break
            start += page_size

        return all_results
