#!/bin/sh
set -e
python - <<'PY'
import os
import sys
import time

from sqlalchemy import create_engine, text

url = os.environ.get("DATABASE_URL", "")
if url.startswith("postgresql"):
    engine = create_engine(url)
    for attempt in range(30):
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            break
        except Exception as exc:
            print(f"waiting for database ({attempt + 1}/30): {exc}", flush=True)
            time.sleep(2)
    else:
        sys.exit(1)
PY
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
