"""JSON persistence for character profiles (atomic writes)."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Dict, List, Optional

from profiles.models import CharacterProfile, ProfileError, default_profiles

SCHEMA_VERSION = 1


class ProfileStore:
    """Profiles on disk: seeded with Impulso/Tritenks on first use.

    A corrupt file is never silently overwritten: loading raises
    ProfileError so the operator can fix or remove it deliberately.
    """

    def __init__(self, path: str = "data/profiles.json") -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._profiles: Dict[str, CharacterProfile] = {}
        self._active_id: Optional[str] = None
        self._loaded = False

    def load(self) -> None:
        with self._lock:
            if self._loaded:
                return
            if not self.path.is_file():
                self._profiles = {p.id: p for p in default_profiles()}
                self._active_id = None
                self._loaded = True
                self._save_locked()
                return
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                profiles = [CharacterProfile.from_dict(p)
                            for p in raw["profiles"]]
            except (ValueError, KeyError, TypeError) as exc:
                raise ProfileError(
                    f"profiles file {self.path} is invalid: {exc}. "
                    "Fix it or delete it to reseed defaults."
                ) from None
            ids = [p.id for p in profiles]
            if len(ids) != len(set(ids)):
                raise ProfileError(
                    f"duplicate profile ids in {self.path}: {ids}")
            self._profiles = {p.id: p for p in profiles}
            active = raw.get("active_profile_id")
            self._active_id = active if active in self._profiles else None
            self._loaded = True

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": SCHEMA_VERSION,
            "active_profile_id": self._active_id,
            "profiles": [p.to_dict() for p in self.list_profiles()],
        }
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8")
        os.replace(tmp, self.path)

    def list_profiles(self) -> List[CharacterProfile]:
        self.load()
        return [self._profiles[k] for k in sorted(self._profiles)]

    def get(self, profile_id: str) -> Optional[CharacterProfile]:
        self.load()
        return self._profiles.get(profile_id)

    @property
    def active_id(self) -> Optional[str]:
        self.load()
        return self._active_id

    def upsert(self, profile: CharacterProfile) -> CharacterProfile:
        with self._lock:
            self.load()
            self._profiles[profile.id] = profile
            self._save_locked()
            return profile

    def delete(self, profile_id: str) -> bool:
        with self._lock:
            self.load()
            if profile_id not in self._profiles:
                return False
            if profile_id == self._active_id:
                raise ProfileError(
                    "cannot delete the active profile; select another "
                    "profile or clear it first")
            del self._profiles[profile_id]
            self._save_locked()
            return True

    def set_active(self, profile_id: Optional[str]) -> None:
        with self._lock:
            self.load()
            if profile_id is not None and profile_id not in self._profiles:
                raise ProfileError(f"unknown profile {profile_id!r}")
            self._active_id = profile_id
            self._save_locked()
