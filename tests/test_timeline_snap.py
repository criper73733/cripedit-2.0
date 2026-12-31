from __future__ import annotations

from fractions import Fraction
from types import SimpleNamespace
import unittest

from src.editor.timeline_canvas import TimelineCanvas
from src.editor.timeline_model import MediaAsset, MediaType, TimelineProject, TimelineTrack


class _SnapHarness:
    LABEL_WIDTH = TimelineCanvas.LABEL_WIDTH
    RULER_HEIGHT = TimelineCanvas.RULER_HEIGHT
    TRACK_HEIGHT = TimelineCanvas.TRACK_HEIGHT
    SNAP_TOLERANCE_PX = TimelineCanvas.SNAP_TOLERANCE_PX

    def __init__(self) -> None:
        self.zoom = 2.0
        self.snap_enabled = True
        self.project = SimpleNamespace(
            playhead_frame=Fraction(12),
            clips={
                "other": SimpleNamespace(
                    timeline_start_frame=Fraction(40),
                    timeline_end_frame=Fraction(80),
                )
            },
        )

    @property
    def playhead_frame(self) -> Fraction:
        return self.project.playhead_frame

    def _snap_frame(
        self,
        frame: Fraction,
        *,
        exclude_clip_ids: set[str] | None = None,
        include_playhead: bool = True,
    ) -> Fraction:
        return TimelineCanvas._snap_frame(
            self,
            frame,
            exclude_clip_ids=exclude_clip_ids,
            include_playhead=include_playhead,
        )


class _DropHarness(_SnapHarness):
    def __init__(self, project: TimelineProject) -> None:
        super().__init__()
        self.project = project
        self.selected_clip_ids: set[str] = set()
        self.notifications: list[tuple[str, list[str]]] = []
        self._playhead_items = None

    def _compatible_track_for_drop(self, y: float, media_type: MediaType):
        return TimelineCanvas._compatible_track_for_drop(self, y, media_type)

    def _drop_track_type(self, media_type: MediaType) -> MediaType | None:
        return TimelineCanvas._drop_track_type(media_type)

    def _track_at_y(self, y: float):
        return TimelineCanvas._track_at_y(self, y)

    def _snap_frame(
        self,
        frame: Fraction,
        *,
        exclude_clip_ids: set[str] | None = None,
        include_playhead: bool = True,
    ) -> Fraction:
        return TimelineCanvas._snap_frame(
            self,
            frame,
            exclude_clip_ids=exclude_clip_ids,
            include_playhead=include_playhead,
        )

    def _x_frame(self, x: float) -> Fraction:
        return TimelineCanvas._x_frame(self, x)

    def redraw(self) -> None:
        pass

    def set_playhead(self, frame: Fraction, notify: bool = False) -> None:
        TimelineCanvas.set_playhead(self, frame, notify=notify)

    def _notify(self, action: str, clip_ids: list[str]) -> None:
        self.notifications.append((action, clip_ids))


class TimelineSnapTests(unittest.TestCase):
    def setUp(self) -> None:
        self.canvas = _SnapHarness()

    def test_snaps_to_nearby_playhead_and_clip_edges(self) -> None:
        self.assertEqual(self.canvas._snap_frame(Fraction(10)), Fraction(12))
        self.assertEqual(
            self.canvas._snap_frame(Fraction(36), include_playhead=False),
            Fraction(40),
        )

    def test_does_not_snap_outside_pixel_threshold_or_when_disabled(self) -> None:
        self.assertEqual(
            self.canvas._snap_frame(Fraction(20), include_playhead=False),
            Fraction(20),
        )
        self.canvas.snap_enabled = False
        self.assertEqual(self.canvas._snap_frame(Fraction(10)), Fraction(10))

    def test_dropping_media_uses_compatible_track_and_updates_playhead(self) -> None:
        project = TimelineProject(timeline_fps=Fraction(30))
        video_track = TimelineTrack("VIDEO 1", MediaType.VIDEO)
        audio_track = TimelineTrack("AUDIO 1", MediaType.AUDIO)
        project.add_track(video_track)
        project.add_track(audio_track)
        asset = MediaAsset(
            path="sample.mp4",
            media_type=MediaType.VIDEO,
            source_fps=Fraction(30),
            duration_source_frames=Fraction(30),
        )
        project.add_media(asset)
        canvas = _DropHarness(project)
        canvas.snap_enabled = False

        clip = TimelineCanvas.add_media_asset(
            canvas,
            asset,
            TimelineCanvas.LABEL_WIDTH + 20,
            TimelineCanvas.RULER_HEIGHT + TimelineCanvas.TRACK_HEIGHT + 20,
        )

        self.assertIsNotNone(clip)
        assert clip is not None
        self.assertEqual(clip.track_id, video_track.track_id)
        self.assertEqual(clip.timeline_start_frame, Fraction(10))
        self.assertEqual(project.playhead_frame, Fraction(10))
        self.assertEqual(
            canvas.notifications,
            [("playhead", []), ("edit", [clip.clip_id])],
        )


if __name__ == "__main__":
    unittest.main()
