from __future__ import annotations

from types import SimpleNamespace
import unittest

from src.editor.ctk_app import CripeditWindow
from src.editor.localization import translate


class _WorkspaceRecorder:
    def __init__(self) -> None:
        self.column_minimums: dict[int, int] = {}

    def grid_columnconfigure(self, column: int, *, minsize: int) -> None:
        self.column_minimums[column] = minsize


class _ResizeHarness:
    def __init__(self) -> None:
        self.media_panel_width = 225
        self.inspector_panel_width = 240
        self._panel_resize_state: tuple[str, int, int] | None = None
        self.workspace = _WorkspaceRecorder()


class _ShortcutHarness:
    def __init__(self) -> None:
        self.focus = object()
        self.actions: list[str] = []

    def focus_get(self) -> object:
        return self.focus

    def split_selected(self) -> None:
        self.actions.append("split")

    def save_project(self) -> None:
        self.actions.append("save")


class PanelResizeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.window = _ResizeHarness()

    def resize(self, panel: str, start_x: int, end_x: int) -> None:
        CripeditWindow._start_panel_resize(
            self.window,
            SimpleNamespace(x_root=start_x),
            panel,
        )
        CripeditWindow._resize_panel(
            self.window,
            SimpleNamespace(x_root=end_x),
            panel,
        )

    def test_media_panel_expands_and_respects_minimum_width(self) -> None:
        self.resize("media", 100, 160)

        self.assertEqual(self.window.media_panel_width, 285)
        self.assertEqual(self.window.workspace.column_minimums[0], 285)

        self.resize("media", 160, -1000)

        self.assertEqual(self.window.media_panel_width, 180)

    def test_inspector_panel_resizes_in_opposite_direction_and_is_bounded(self) -> None:
        self.resize("inspector", 500, 530)

        self.assertEqual(self.window.inspector_panel_width, 210)
        self.assertEqual(self.window.workspace.column_minimums[4], 210)

        self.resize("inspector", 530, 400)

        self.assertEqual(self.window.inspector_panel_width, 340)

    def test_empty_state_prompts_are_translated(self) -> None:
        prompt = "Import media to start editing the timeline."

        self.assertEqual(translate(prompt, "en"), prompt)
        self.assertNotEqual(translate(prompt, "uz"), prompt)
        self.assertNotEqual(translate(prompt, "ru"), prompt)

    def test_export_progress_messages_are_translated(self) -> None:
        for prompt in ("Exporting video...", "Cancelling export...", "Export cancelled"):
            self.assertNotEqual(translate(prompt, "uz"), prompt)
            self.assertNotEqual(translate(prompt, "ru"), prompt)

    def test_action_tooltips_are_translated(self) -> None:
        prompts = (
            "Create a new project",
            "Open an existing project",
            "Save the current project",
            "Import video, audio, or image files",
            "Export the timeline to a video file",
            "Play or pause the preview (Space)",
            "Split selected clips at the playhead (S)",
            "Zoom in on the timeline",
        )
        for prompt in prompts:
            with self.subTest(prompt=prompt):
                self.assertNotEqual(translate(prompt, "uz"), prompt)
                self.assertNotEqual(translate(prompt, "ru"), prompt)


class ShortcutTests(unittest.TestCase):
    def test_split_and_save_shortcuts_dispatch_actions(self) -> None:
        window = _ShortcutHarness()

        self.assertEqual(CripeditWindow._split_shortcut(window, SimpleNamespace()), "break")
        self.assertEqual(CripeditWindow._save_shortcut(window, SimpleNamespace()), "break")
        self.assertEqual(window.actions, ["split", "save"])


if __name__ == "__main__":
    unittest.main()
