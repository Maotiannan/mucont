from pathlib import Path


def find_repo_root(start: Path | None = None) -> Path:
    cursor = (start or Path(__file__)).resolve()
    for candidate in [cursor, *cursor.parents]:
        version_file = candidate / "VERSION"
        if version_file.exists():
            return candidate
    raise RuntimeError("VERSION file not found")


def read_version() -> str:
    version_file = find_repo_root() / "VERSION"
    return version_file.read_text(encoding="utf-8").strip()
