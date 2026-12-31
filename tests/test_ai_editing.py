import json
import unittest
from fractions import Fraction

from src.editor.ai_editing import KeepSegment, build_trimmed_project, parse_keep_segments
from src.editor.project_settings import ProjectSettings
from src.editor.timeline_model import (
    MediaAsset,
    MediaType,
    TimelineClip,
    TimelineProject,
    TimelineTrack,
)


class ParseKeepSegmentsTests(unittest.TestCase):
    def test_parses_valid_chronological_segments(self) -> None:
        response = json.dumps({"segments": [{"start": 2, "end": 4}, {"start": 6, "end": 8}]})

        segments = parse_keep_segments(response, clip_start=1, clip_end=10)

        self.assertEqual([(segment.start, segment.end) for segment in segments], [(2, 4), (6, 8)])

    def test_rejects_segments_outside_the_selected_clip(self) -> None:
        response = json.dumps({"segments": [{"start": 0, "end": 2}]})

        with self.assertRaisesRegex(ValueError, "outside the selected clip"):
            parse_keep_segments(response, clip_start=1, clip_end=10)

    def test_rejects_overlapping_or_unordered_segments(self) -> None:
        response = json.dumps({"segments": [{"start": 3, "end": 5}, {"start": 4, "end": 6}]})

        with self.assertRaisesRegex(ValueError, "overlapping or unordered"):
            parse_keep_segments(response, clip_start=1, clip_end=10)

    def test_rejects_empty_keep_segment_list(self) -> None:
        with self.assertRaisesRegex(ValueError, "no segments"):
            parse_keep_segments('{"segments":[]}', clip_start=1, clip_end=10)


class BuildTrimmedProjectTests(unittest.TestCase):
    def test_removes_unwanted_ranges_and_ripples_later_clips(self) -> None:
        project = TimelineProject(timeline_fps=Fraction(30), settings=ProjectSettings(fps=30))
        video_track = TimelineTrack("VIDEO 1", MediaType.VIDEO)
        audio_track = TimelineTrack("AUDIO 1", MediaType.AUDIO)
        project.add_track(video_track)
        project.add_track(audio_track)
        video = MediaAsset(
            path="video.mp4",
            media_type=MediaType.VIDEO,
            source_fps=Fraction(30),
            duration_source_frames=Fraction(600),
        )
        audio = MediaAsset(
            path="audio.wav",
            media_type=MediaType.AUDIO,
            source_fps=Fraction(30),
            duration_source_frames=Fraction(600),
        )
        project.add_media(video)
        project.add_media(audio)
        selected = TimelineClip(
            media_id=video.media_id,
            track_id=video_track.track_id,
            timeline_start_frame=Fraction(0),
            source_start_frame=Fraction(0),
            source_end_frame=Fraction(300),
            media_type=MediaType.VIDEO,
            source_fps=Fraction(30),
            timeline_fps=Fraction(30),
        )
        later = TimelineClip(
            media_id=audio.media_id,
            track_id=audio_track.track_id,
            timeline_start_frame=Fraction(300),
            source_start_frame=Fraction(0),
            source_end_frame=Fraction(300),
            media_type=MediaType.AUDIO,
            source_fps=Fraction(30),
            timeline_fps=Fraction(30),
        )
        project.add_clip(selected)
        project.add_clip(later)
        project.set_playhead(360)

        result, new_ids, removed = build_trimmed_project(
            project,
            selected.clip_id,
            [KeepSegment(0, 2), KeepSegment(5, 8)],
        )

        self.assertNotIn(selected.clip_id, result.clips)
        self.assertEqual(len(new_ids), 2)
        self.assertEqual(removed, Fraction(150))
        self.assertEqual(
            [(result.clips[clip_id].source_start_frame, result.clips[clip_id].source_end_frame) for clip_id in new_ids],
            [(Fraction(0), Fraction(60)), (Fraction(150), Fraction(240))],
        )
        self.assertEqual(result.clips[later.clip_id].timeline_start_frame, Fraction(150))
        self.assertEqual(result.playhead_frame, Fraction(210))
        self.assertEqual(project.clips[selected.clip_id].duration_frames, Fraction(300))


if __name__ == "__main__":
    unittest.main()
