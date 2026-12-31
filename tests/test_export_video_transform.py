from __future__ import annotations

from fractions import Fraction
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from src.editor.preview_renderer import render_project_preview
from src.editor.exporter import ExportCancelledError, export_timeline
from src.editor.project_settings import ProjectSettings
from src.editor.timeline_model import (
    ChromaKeySettings,
    MediaAsset,
    MediaType,
    TimelineClip,
    TimelineProject,
    TimelineTrack,
    TransformState,
)


class VideoExportTransformTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="cripedit-export-transform-test-")
        self.addCleanup(self.temp_dir.cleanup)
        self.directory = Path(self.temp_dir.name)
        self.source_path = self.directory / "source.mkv"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=red:s=32x24:r=30:d=1",
                "-c:v",
                "ffv1",
                str(self.source_path),
            ],
            check=True,
            capture_output=True,
        )

    def make_project(
        self,
        *,
        transform: TransformState | None = None,
        source_path: Path | None = None,
        background_color: str = "#0000ff",
        chroma_key: ChromaKeySettings | None = None,
    ) -> TimelineProject:
        settings = ProjectSettings(
            width=96,
            height=64,
            fps=30,
            background_color=background_color,
            aspect_ratio=Fraction(3, 2),
            preset_name="Custom",
        )
        project = TimelineProject(timeline_fps=Fraction(30), settings=settings)
        track = TimelineTrack("VIDEO 1", MediaType.VIDEO)
        project.add_track(track)
        asset = MediaAsset(
            path=str(source_path or self.source_path),
            media_type=MediaType.VIDEO,
            source_fps=Fraction(30),
            duration_source_frames=Fraction(30),
        )
        project.add_media(asset)
        clip = TimelineClip(
            media_id=asset.media_id,
            track_id=track.track_id,
            timeline_start_frame=Fraction(0),
            source_start_frame=Fraction(0),
            source_end_frame=Fraction(30),
            media_type=MediaType.VIDEO,
            source_fps=Fraction(30),
            timeline_fps=Fraction(30),
            transform=transform or TransformState(),
            chroma_key=chroma_key or ChromaKeySettings(),
        )
        project.add_clip(clip)
        return project

    def export_frame(self, project: TimelineProject, *, at_seconds: float = 0.5) -> Image.Image:
        output_path = self.directory / "export.mp4"
        export_timeline(project, str(output_path), width=96, height=64)
        decoded = subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-ss",
                str(at_seconds),
                "-i",
                str(output_path),
                "-frames:v",
                "1",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "pipe:1",
            ],
            check=True,
            capture_output=True,
        )
        return Image.frombytes("RGB", (96, 64), decoded.stdout)

    def decode_preview_source_frame(self, path: Path, *, at_seconds: float = 0.5) -> Image.Image:
        decoded = subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-ss",
                str(at_seconds),
                "-i",
                str(path),
                "-an",
                "-sn",
                "-dn",
                "-vf",
                "setpts=PTS,fps=30/1,scale=96:64:force_original_aspect_ratio=decrease,"
                "pad=96:64:(ow-iw)/2:(oh-ih)/2,setsar=1,format=rgb24",
                "-frames:v",
                "1",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "pipe:1",
            ],
            check=True,
            capture_output=True,
        )
        return Image.frombytes("RGB", (96, 64), decoded.stdout)

    def render_preview_frame(self, project: TimelineProject, source_path: Path) -> Image.Image:
        clip = next(iter(project.clips.values()))
        preview, _ = render_project_preview(
            project,
            Fraction(15),
            (96, 64),
            video_frames={clip.clip_id: self.decode_preview_source_frame(source_path)},
        )
        return preview

    def assert_matches_preview(
        self,
        exported: Image.Image,
        preview: Image.Image,
        *,
        max_mean_error: float = 12,
    ) -> None:
        channel_errors = ImageStat.Stat(ImageChops.difference(exported, preview)).mean
        mean_channel_error = sum(channel_errors) / len(channel_errors)
        self.assertLess(
            mean_channel_error,
            max_mean_error,
            f"Export differs from Preview by {mean_channel_error:.1f} mean channel levels.",
        )

    def assert_pixel_near(self, image: Image.Image, point: tuple[int, int], color: str) -> None:
        actual = image.getpixel(point)
        expected = Image.new("RGB", (1, 1), color).getpixel((0, 0))
        self.assertLessEqual(
            max(abs(channel - target) for channel, target in zip(actual, expected)),
            35,
            f"Pixel {point} was {actual}, expected near {expected}.",
        )

    def test_video_position_and_scale_match_preview_transform(self) -> None:
        project = self.make_project(
            transform=TransformState(
                position_x=Fraction(1, 4),
                position_y=Fraction(1, 2),
                scale_x=Fraction(1, 2),
                scale_y=Fraction(1, 2),
            )
        )

        preview = self.render_preview_frame(project, self.source_path)
        frame = self.export_frame(project)

        self.assert_pixel_near(frame, (24, 32), "#ff0000")
        self.assert_pixel_near(frame, (1, 32), "#000000")
        self.assert_pixel_near(frame, (72, 32), "#0000ff")
        self.assert_matches_preview(frame, preview)

    def test_video_rotation_matches_preview_counterclockwise_direction(self) -> None:
        marked_source = self.directory / "marked-source.mkv"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=red:s=32x24:r=30:d=1",
                "-vf",
                "drawbox=x=2:y=2:w=8:h=6:color=yellow:t=fill",
                "-c:v",
                "ffv1",
                str(marked_source),
            ],
            check=True,
            capture_output=True,
        )
        project = self.make_project(
            source_path=marked_source,
            background_color="#000000",
            transform=TransformState(rotation_degrees=Fraction(90)),
        )

        preview = self.render_preview_frame(project, marked_source)
        frame = self.export_frame(project)

        self.assert_pixel_near(frame, (29, 61), "#ffff00")
        self.assert_pixel_near(frame, (18, 13), "#ff0000")
        self.assert_matches_preview(frame, preview)

        angled_project = self.make_project(
            source_path=marked_source,
            background_color="#000000",
            transform=TransformState(rotation_degrees=Fraction(33)),
        )
        angled_preview = self.render_preview_frame(angled_project, marked_source)
        angled_export = self.export_frame(angled_project)
        self.assert_matches_preview(angled_export, angled_preview)

    def test_video_opacity_matches_preview_alpha_compositing(self) -> None:
        project = self.make_project(
            transform=TransformState(opacity=Fraction(1, 2)),
        )

        preview = self.render_preview_frame(project, self.source_path)
        frame = self.export_frame(project)

        self.assert_pixel_near(frame, (48, 32), "#800080")
        self.assert_matches_preview(frame, preview)

    def test_video_chroma_key_removes_key_color_and_keeps_subject(self) -> None:
        greenscreen_source = self.directory / "greenscreen-source.mkv"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=0x00ff00:s=32x24:r=30:d=1",
                "-vf",
                "drawbox=x=12:y=8:w=8:h=8:color=red:t=fill",
                "-c:v",
                "ffv1",
                str(greenscreen_source),
            ],
            check=True,
            capture_output=True,
        )
        project = self.make_project(
            source_path=greenscreen_source,
            chroma_key=ChromaKeySettings(enabled=True, spill_suppression=Fraction(0)),
        )

        preview = self.render_preview_frame(project, greenscreen_source)
        frame = self.export_frame(project)

        self.assert_pixel_near(frame, (12, 12), "#0000ff")
        self.assert_pixel_near(frame, (48, 32), "#ff0000")
        self.assert_matches_preview(frame, preview)

    def test_export_reports_ffmpeg_progress_until_complete(self) -> None:
        project = self.make_project()
        output_path = self.directory / "progress.mp4"
        progress_values: list[float] = []

        export_timeline(
            project,
            str(output_path),
            width=96,
            height=64,
            progress_callback=progress_values.append,
        )

        self.assertTrue(output_path.is_file())
        self.assertTrue(progress_values)
        self.assertEqual(progress_values[0], 0.0)
        self.assertEqual(progress_values[-1], 1.0)
        self.assertEqual(progress_values, sorted(progress_values))

    def test_cancelled_export_preserves_existing_destination(self) -> None:
        project = self.make_project()
        output_path = self.directory / "cancelled.mp4"
        output_path.write_bytes(b"existing export")
        cancel_event = threading.Event()

        def cancel_immediately(_progress: float) -> None:
            cancel_event.set()

        with self.assertRaises(ExportCancelledError):
            export_timeline(
                project,
                str(output_path),
                width=96,
                height=64,
                progress_callback=cancel_immediately,
                cancel_event=cancel_event,
            )

        self.assertEqual(output_path.read_bytes(), b"existing export")

    def test_chroma_key_options_match_preview_render(self) -> None:
        greenscreen_source = self.directory / "feathered-greenscreen-source.mkv"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=0x00ff00:s=32x24:r=30:d=1",
                "-vf",
                "drawbox=x=12:y=8:w=8:h=8:color=0x20d020:t=fill",
                "-c:v",
                "ffv1",
                str(greenscreen_source),
            ],
            check=True,
            capture_output=True,
        )
        project = self.make_project(
            source_path=greenscreen_source,
            chroma_key=ChromaKeySettings(
                enabled=True,
                edge_cleanup=Fraction(1),
                feather=Fraction(1, 2),
                spill_suppression=Fraction(1, 2),
                opacity=Fraction(3, 4),
            ),
        )
        preview = self.render_preview_frame(project, greenscreen_source)
        exported = self.export_frame(project)

        self.assert_matches_preview(exported, preview)


if __name__ == "__main__":
    unittest.main()
