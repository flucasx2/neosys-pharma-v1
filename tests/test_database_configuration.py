"""Configuration database: imports hors base et URL fournie explicitement."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class DatabaseConfigurationTests(unittest.TestCase):
    def test_application_import_is_lazy_and_database_access_requires_url(self):
        script = """
from neosys_pharma.infrastructure.config import get_settings, require_database_url
from neosys_pharma.presentation.app import app
from neosys_pharma.infrastructure.database import SessionLocal, engine

assert app is not None
assert engine is None
assert get_settings().database_url is None
try:
    SessionLocal()
except RuntimeError as exc:
    assert str(exc) == "DATABASE_URL must be configured before opening a database session."
else:
    raise AssertionError("A database session was created without DATABASE_URL")

import os
os.environ["DATABASE_URL"] = "sqlite+pysqlite:///:memory:"
get_settings.cache_clear()
assert require_database_url() == "sqlite+pysqlite:///:memory:"
session = SessionLocal()
session.close()
"""
        env = os.environ.copy()
        env.pop("DATABASE_URL", None)
        env["PYTHONPATH"] = str(ROOT / "src")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        with tempfile.TemporaryDirectory(prefix="neosys-config-test-") as cwd:
            result = subprocess.run(
                [sys.executable, "-c", script],
                cwd=cwd,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(
            result.returncode,
            0,
            msg=(
                "Configuration import/session test failed in the isolated child process "
                f"(exit code {result.returncode}); child output is suppressed to avoid "
                "disclosing environment data."
            ),
        )


if __name__ == "__main__":
    unittest.main()
