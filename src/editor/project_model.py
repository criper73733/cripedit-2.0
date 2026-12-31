from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import List


@dataclass
class TimelineClip:
    clip_id: str
    path: str
    name: str
    source_start: float = 0.0
    source_end: float = 0.0
    trim_start: float = 0.0
    trim_end: float = 0.0

    @property
    def duration(self) -> float:
        return max(0.0, self.trim_end - self.trim_start)

    def to_dict(self) -> dict:
        return {
            "clip_id": self.clip_id,
            "path": self.path,
            "name": self.name,
            "source_start": self.source_start,
            "source_end": self.source_end,
            "trim_start": self.trim_start,
            "trim_end": self.trim_end,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "TimelineClip":
        return cls(
            clip_id=data.get("clip_id", "clip"),
            path=data.get("path", ""),
            name=data.get("name", "clip"),
            source_start=float(data.get("source_start", 0.0)),
            source_end=float(data.get("source_end", 0.0)),
            trim_start=float(data.get("trim_start", 0.0)),
            trim_end=float(data.get("trim_end", 0.0)),
        )


@dataclass
class ProjectState:
    project_name: str = "untitled"
    clips: List[TimelineClip] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "project_name": self.project_name,
            "clips": [clip.to_dict() for clip in self.clips],
        }

    @classmethod
    def from_dict(cls, payload: dict) -> "ProjectState":
        return cls(
            project_name=payload.get("project_name", "untitled"),
            clips=[TimelineClip.from_dict(item) for item in payload.get("clips", [])],
        )

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(self.to_dict(), handle, indent=2)

    @classmethod
    def load(cls, path: str) -> "ProjectState":
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        return cls.from_dict(payload)
