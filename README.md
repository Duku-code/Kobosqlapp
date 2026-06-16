# Kobosqlapp
Kobo-to-SQL automates ingestion of KoboToolbox field data into Microsoft SQL Server. It parses Kobo form definitions to generate table DDL, syncs historical submissions via the Kobo API, and supports webhook-driven/upsert workflows. A minimal Streamlit dashboard (app.py) provides secure credential input (via .env), run/status controls, and logs.
