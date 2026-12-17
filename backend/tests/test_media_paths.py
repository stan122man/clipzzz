from __future__ import annotations

import pytest

from backend.app.services.media import MediaError, resolve_local_media_path


def test_existing_local_media_path_is_preserved(tmp_path):
    selected = tmp_path / "clip.mp4"
    selected.write_bytes(b"video")

    assert resolve_local_media_path(str(selected)) == selected.resolve()


def test_missing_space_before_extension_recovers_file_in_selected_folder(tmp_path):
    folder = tmp_path / "travel"
    folder.mkdir()
    actual = folder / "travel .mp4"
    actual.write_bytes(b"finished clip")

    assert resolve_local_media_path(str(folder / "travel.mp4")) == actual.resolve()


def test_ambiguous_whitespace_matches_are_not_guessed(tmp_path):
    folder = tmp_path / "travel"
    folder.mkdir()
    (folder / "travel .mp4").write_bytes(b"first")
    (folder / "travel  .mp4").write_bytes(b"second")

    with pytest.raises(MediaError, match="local media path is unavailable"):
        resolve_local_media_path(str(folder / "travel.mp4"))


def test_missing_filename_does_not_search_another_folder(tmp_path):
    selected_folder = tmp_path / "selected"
    selected_folder.mkdir()
    other_folder = tmp_path / "other"
    other_folder.mkdir()
    (other_folder / "travel .mp4").write_bytes(b"not selected")

    with pytest.raises(MediaError, match="local media path is unavailable"):
        resolve_local_media_path(str(selected_folder / "travel.mp4"))


def test_network_media_paths_remain_blocked():
    with pytest.raises(MediaError, match="network/UNC media paths"):
        resolve_local_media_path(r"\\server\videos\clip.mp4")
