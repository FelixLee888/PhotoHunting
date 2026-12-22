from pathlib import Path

from app.core.config import Settings


def resolve_source_path(source_path: str, settings: Settings) -> Path:
    for source_prefix, target_prefix in sorted(
        settings.source_path_mappings.items(), key=lambda mapping: len(mapping[0]), reverse=True
    ):
        source_prefix = source_prefix.rstrip("/")
        if source_path == source_prefix or source_path.startswith(source_prefix + "/"):
            return Path(target_prefix) / source_path[len(source_prefix):].lstrip("/")
    return Path(source_path)


def canonical_source_path(local_path: Path, settings: Settings) -> str:
    path = str(local_path)
    for source_prefix, target_prefix in sorted(
        settings.source_path_mappings.items(), key=lambda mapping: len(mapping[1]), reverse=True
    ):
        target_prefix = target_prefix.rstrip("/")
        if path == target_prefix or path.startswith(target_prefix + "/"):
            return source_prefix.rstrip("/") + path[len(target_prefix):]
    return path
