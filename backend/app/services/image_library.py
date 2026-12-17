"""User-visible image copies; never move media referenced by saved timelines."""
from __future__ import annotations

import hashlib
import re
import shutil
import tempfile
from pathlib import Path


class ImageLibrary:
    def __init__(self, config, db):
        self.db = db
        self.root = (config.generated_images_dir or config.output_dir.parent / "images").resolve()
        self.media_root = (config.cache_dir / "broll").resolve()

    def folder(self, candidate_id: str, title: str) -> Path:
        # Persist the first folder name so later clip renames don't scatter images.
        key = f"image_maker_folder:{candidate_id}"
        with self.db.transaction() as connection:
            row = connection.execute("SELECT value FROM app_preferences WHERE key=?", (key,)).fetchone()
            if row:
                name = row["value"]
            else:
                title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', ' ', title)
                title = re.sub(r'\s+', ' ', title).strip(' .')[:80].rstrip(' .') or "Untitled clip"
                # Also handles reserved Windows names and clips with identical titles.
                if title.split('.')[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
                    title = "Clip " + title
                name = f"{title} [{hashlib.sha256(candidate_id.encode()).hexdigest()[:12]}]"
                connection.execute("INSERT INTO app_preferences(key,value) VALUES (?,?)", (key, name))
        if Path(name).name != name or name in {".", ".."}:
            raise ValueError("The saved image folder is invalid.")
        folder = self.root / name
        if folder.resolve().parent != self.root:
            raise ValueError("The image folder must stay inside the images library.")
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def archive(self, candidate_id: str, title: str, source: Path) -> Path:
        source = source.resolve()
        if source.parent != self.media_root or not source.name.startswith("ai-image-") or source.suffix.lower() not in {".png", ".jpg", ".webp"}:
            raise ValueError("Only generated Clipzzz images can be saved here.")
        if not source.is_file():
            raise FileNotFoundError("The generated image is no longer in the media library.")
        folder = self.folder(candidate_id, title)
        target = folder / source.name
        if target.resolve().parent != folder.resolve() or target.is_symlink():
            raise ValueError("The saved image must stay inside its clip folder.")
        # Leave the user's saved copy alone, even if they edited it themselves.
        if target.exists():
            if not target.is_file():
                raise ValueError("An image filename is already used by a folder.")
            return target
        # Write a complete temporary file first; an interrupted copy is never
        # mistaken for a completed image on the next startup.
        with tempfile.NamedTemporaryFile(dir=folder, suffix=".partial", delete=False) as handle:
            temporary = Path(handle.name)
        try:
            shutil.copyfile(source, temporary)
            if not target.exists():
                temporary.rename(target)
        finally:
            temporary.unlink(missing_ok=True)
        return target
