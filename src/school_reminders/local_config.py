"""Locate private configuration files for local runs."""

from pathlib import Path


def local_secret_path(filename: str) -> Path:
    """Prefer the working directory, then fall back to the source checkout."""
    relative_path = Path(".secrets") / filename
    if relative_path.is_file():
        return relative_path

    source_directory = Path(__file__).resolve().parent.parent
    if source_directory.name == "src":
        return source_directory.parent / relative_path
    return relative_path
