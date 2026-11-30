"""Create / migrate the SQLite database. Safe to run repeatedly."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.config import load_settings  # noqa: E402
from app.database.connection import migrate  # noqa: E402

if __name__ == "__main__":
    s = load_settings()
    print(f"DB: {s.db_path} -> schema version {migrate(s.db_path)}")
