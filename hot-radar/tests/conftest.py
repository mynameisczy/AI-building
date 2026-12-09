import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("HOTRADAR_SCHEDULER", "0")

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def search_payload() -> dict:
    return json.loads((FIXTURES / "firecrawl_search_ai_coding.json").read_text(encoding="utf-8"))


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    from hotradar import db
    from hotradar.config import settings

    monkeypatch.setattr(settings, "db_path", str(tmp_path / "test.db"))
    db.init_db()
    return settings.db_path
