from __future__ import annotations

from pathlib import Path

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENV_FILES = (".env", ".env.local")


def load_project_dotenv(*extra_files: str) -> list[Path]:
    loaded_files: list[Path] = []
    for env_name in (*DEFAULT_ENV_FILES, *extra_files):
        env_path = PROJECT_ROOT / env_name
        if not env_path.exists():
            continue
        load_dotenv(env_path, override=True)
        loaded_files.append(env_path)
    return loaded_files
