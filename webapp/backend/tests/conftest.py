import os
import sys
import tempfile
from pathlib import Path

# O conftest roda antes de qualquer teste importar main/database: nunca usar o banco real.
os.environ["DATABASE_URL"] = f"sqlite:///{Path(tempfile.mkdtemp()).as_posix()}/teste.db"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
