"""The video about the app can be made.

`make demo-video` runs this file too, and then keeps the video in docs/video/. Without that, only
one frame of every scene is drawn: whether the video is good is for the person who commits it.
"""

import os
from pathlib import Path

import pytest

from domain.clock import FakeClock
from persistence.models import ParentAccount
from tests.browser.conftest import NewContext
from tests.browser.demo_music import (
    ANSWER,
    CHORDS,
    INTEREST,
    QUESTION,
    SAVED,
    SECONDS_PER_BAR,
    compose,
    write_music,
)
from tests.browser.demo_video import (
    SCRIPTS,
    Script,
    Stage,
    presses,
    take_scenes,
    write_video,
)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("script", SCRIPTS, ids=lambda script: script.family.language)
def test_the_video_can_be_made(
    server: None,
    eva: ParentAccount,
    clock: FakeClock,
    new_context: NewContext,
    script: Script,
    tmp_path: Path,
):
    scenes = take_scenes(new_context, clock, script, tmp_path)
    assert {scene.text for scene in scenes} == set(range(len(script.texts)))
    stage = Stage(new_context, script, scenes, tmp_path)
    second, frames, starts = 0.0, set(), {}
    text = None
    for scene in scenes:
        starts.setdefault(scene.page, second / SECONDS_PER_BAR)
        # Every text starts with a bar of the music.
        assert scene.text == text or second % SECONDS_PER_BAR == 0
        text = scene.text
        frames.add(stage.draw(second + scene.seconds / 2))
        second += scene.seconds
    assert len(frames) == len(scenes)
    assert second == len(CHORDS) * SECONDS_PER_BAR
    sounds = {"saved": SAVED, "interest": INTEREST, "question": QUESTION, "answer": ANSWER}
    assert {page: starts[page] for page in sounds} == sounds
    assert compose(presses(scenes)).midi().startswith(b"MThd")
    if directory := os.environ.get("MFB_DEMO_VIDEO"):
        music = tmp_path / "music.wav"
        write_music(music, presses(scenes))
        write_video(stage, music, Path(directory), script.family.language)
