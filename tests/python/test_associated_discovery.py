import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lib.associated_files import _discover_candidates


def _home(tmp_path):
    for name in ("Documents", "Pictures", "Movies"):
        (tmp_path / name).mkdir()
    return tmp_path


def test_exact_name_catalog_found_in_documents(tmp_path):
    home = _home(tmp_path)
    (home / "Documents" / "CatalogApp").mkdir()
    found = _discover_candidates("com.example.catalog", "CatalogApp", home)
    assert [f["path"] for f in found] == [str(home / "Documents" / "CatalogApp")]
    assert found[0]["candidate"] is True


def test_bundle_id_folder_at_home_root(tmp_path):
    home = _home(tmp_path)
    (home / "com.example.catalog").mkdir()
    found = _discover_candidates("com.example.catalog", "CatalogApp", home)
    assert len(found) == 1


def test_weak_and_nested_matches_hidden(tmp_path):
    home = _home(tmp_path)
    (home / "Documents" / "CatalogApp backups").mkdir()
    (home / "Documents" / "stuff").mkdir()
    (home / "Documents" / "stuff" / "CatalogApp").mkdir()
    (home / "Pictures" / "My CatalogApp photos").mkdir()
    assert _discover_candidates("com.example.catalog", "CatalogApp", home) == []


def test_standard_folders_never_candidates(tmp_path):
    home = _home(tmp_path)
    assert _discover_candidates(None, "Documents", home) == []
