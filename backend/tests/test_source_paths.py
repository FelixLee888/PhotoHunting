from pathlib import Path

from app.core.config import Settings
from app.services.source_paths import canonical_source_path, resolve_source_path


def test_resolve_source_path_uses_longest_matching_prefix():
    settings = Settings(
        _env_file=None,
        source_path_mappings={
            "/share": "/wrong",
            "/share/TS228_Multimedia": "/Volumes/Multimedia",
        },
    )
    assert str(resolve_source_path("/share/TS228_Multimedia/Photo/a.jpg", settings)) == "/Volumes/Multimedia/Photo/a.jpg"
    assert str(resolve_source_path("/share/TS228_Multimedia2/Photo/a.jpg", settings)) == "/wrong/TS228_Multimedia2/Photo/a.jpg"


def test_resolve_source_path_preserves_unmapped_paths():
    settings = Settings(_env_file=None, source_path_mappings={"/share/Public": "/Volumes/Public"})
    assert str(resolve_source_path("/demo/test.jpg", settings)) == "/demo/test.jpg"
    assert str(resolve_source_path("/share/Public/Photo/a.jpg", settings)) == "/Volumes/Public/Photo/a.jpg"


def test_canonical_source_path_preserves_existing_database_identity():
    settings = Settings(
        _env_file=None,
        source_path_mappings={
            "/share/Public": "/Volumes/Public",
            "/share/TS228_Multimedia": "/Volumes/Multimedia",
        },
    )
    local_path = resolve_source_path("/share/TS228_Multimedia/Photo/a.jpg", settings)
    assert canonical_source_path(local_path, settings) == "/share/TS228_Multimedia/Photo/a.jpg"
    assert canonical_source_path(Path("/unmapped/a.jpg"), settings) == "/unmapped/a.jpg"
