import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

_startup_temp_dir = tempfile.mkdtemp(prefix="researchmind-tests-")
os.environ.setdefault("RESEARCH_DB_PATH", os.path.join(_startup_temp_dir, "startup.db"))
os.environ.setdefault("GROQ_API_KEY", "test-groq-key")
os.environ.setdefault("TAVILY_API_KEY", "test-tavily-key")
os.environ.setdefault("SECRET_KEY", "test-session-secret")
os.environ.setdefault("APP_ENV", "testing")


@pytest.fixture(scope="session")
def test_environment(tmp_path_factory):
    temp_dir = tmp_path_factory.mktemp("researchmind")
    os.environ["RESEARCH_DB_PATH"] = str(temp_dir / "test.db")
    os.environ["GROQ_API_KEY"] = "test-groq-key"
    os.environ["TAVILY_API_KEY"] = "test-tavily-key"
    os.environ["SECRET_KEY"] = "test-session-secret"
    os.environ["APP_ENV"] = "testing"
    return temp_dir
