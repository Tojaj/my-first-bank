"""The music of the video, written for its scenes note by note.

At 120 beats a minute a bar takes two seconds, and every text of the video starts with a bar. The
presses of the finger are taken from the scenes; the other sounds belong to a bar of the score.
FluidSynth plays it with the free sounds of FluidR3 GM (MIT licence).
"""

import random
import struct
import subprocess
from collections.abc import Iterable
from pathlib import Path

SECONDS_PER_BEAT = 0.5
SECONDS_PER_BAR = 4 * SECONDS_PER_BEAT
# When the first point of the list appears, and the time to the next one; demo_video.html has them.
FIRST_POINT, NEXT_POINT = 2.0, 1.0

SOUNDS = (
    Path("/usr/share/sounds/sf2/FluidR3_GM.sf2"),  # Debian, Ubuntu
    Path("/usr/share/soundfonts/FluidR3_GM.sf2"),  # Fedora
)

# Channel: instrument of General MIDI, volume, place from left to right, reverb.
GUITAR, BASS, WHISTLE, BELLS, FINGER, COINS, DRUMS = 0, 1, 2, 3, 4, 5, 9
INSTRUMENTS = {
    GUITAR: (24, 80, 50, 45),
    BASS: (32, 94, 64, 45),
    WHISTLE: (78, 74, 74, 70),
    BELLS: (9, 80, 84, 70),
    FINGER: (115, 100, 90, 40),
    COINS: (9, 84, 70, 80),
    DRUMS: (0, 85, 64, 45),
}
KICK, CLAP, SPLASH, SHAKER = 36, 39, 55, 70

CHORDS = (
    *("G", "Em", "C", "D"),  # the list of topics
    *("G", "Em", "C", "D", "C", "D7"),  # envelopes, the deposit
    *("Em", "C", "G", "D"),  # the bonus; the deposit is saved with the last bar
    *("G", "C"),  # the interest
    *("Em", "C", "D"),  # the overview
    *("Am", "G", "D7"),  # the question, and the answer with the second bar
    *("G", "C", "D7", "G"),  # the end
)
QUESTION, ANSWER, LAST = 19, 20, 25
BONUS, SAVED, INTEREST = 10, 13, 14

MELODY = {
    4: "D5:.5 D5:.5 -:.5 G5:.5 B5:.5 A5:.5 G5:1",
    5: "E5:.5 E5:.5 -:.5 G5:.5 B5:.5 A5:.5 G5:1",
    6: "E5:.5 G5:.5 -:.5 A5:.5 C6:1 B5:.5 A5:.5",
    7: "A5:1.5 F#5:.5 D5:1 -:1",
    8: "E5:.5 E5:.5 -:.5 G5:.5 C6:.5 B5:.5 A5:1",
    9: "D6:.5 C6:.5 A5:1 F#5:.5 A5:.5 C6:1",
    10: "B5:1.5 G5:.5 E5:1 G5:1",
    11: "C6:1.5 G5:.5 E5:1 G5:1",
    12: "B5:1 D6:1 B5:.5 A5:.5 G5:1",
    13: "A5:1 F#5:.5 A5:.5 D6:1 -:1",
    14: "D6:2 B5:1 D6:1",
    15: "C6:1.5 B5:.5 G5:2",
    16: "B5:1.5 G5:.5 E5:1 G5:1",
    17: "C6:1 E6:1 C6:1 G5:1",
    18: "A5:.5 F#5:.5 D5:1 A5:1 -:1",
    20: "D5:.5 D5:.5 -:.5 G5:.5 B5:.5 A5:.5 G5:1",
    21: "D6:1 A5:1 F#5:.5 A5:.5 D6:1",
    22: "D5:.5 D5:.5 -:.5 G5:.5 B5:.5 A5:.5 G5:1",
    23: "E5:.5 E5:.5 -:.5 G5:.5 C6:.5 B5:.5 A5:1",
    24: "D6:.5 C6:.5 A5:1 F#5:.5 A5:.5 C6:1",
}
# One note for every point of the list, higher and higher.
POINTS = ("E5", "G5", "C6", "E6", "F#6")

# Beat of the bar, strength, and whether the hand goes up.
STRUM = ((0, 70, False), (1.5, 62, True), (2, 48, False), (3, 64, False), (3.5, 50, True))
_STEPS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_KINDS = {"": (0, 4, 7), "m": (0, 3, 7), "7": (0, 4, 7, 10)}


def pitch(name: str) -> int:
    """The number of a note such as F#5 in MIDI."""
    return _STEPS[name[0]] + name.count("#") + 12 * (int(name[-1]) + 1)


def _bass(chord: str) -> int:
    return pitch(f"{chord[0]}2")


def _strings(chord: str) -> list[int]:
    lowest = 57
    notes = sorted((_bass(chord) + step - lowest) % 12 + lowest for step in _KINDS[chord[1:]])
    return [*notes, notes[0] + 12]


class Score:
    """Notes at their beats from the beginning."""

    def __init__(self) -> None:
        # Small differences, as when people play; the same ones every time.
        self._hand = random.Random(7)  # noqa: S311 - not a secret
        self._events: list[tuple[float, int, bytes]] = []

    def note(
        self, channel: int, beat: float, note: int, beats: float, strength: float, loose: float = 0
    ) -> None:
        beat = max(0, beat + self._hand.uniform(-loose, loose))
        strength = max(1, min(127, round(strength + self._hand.uniform(-5, 5))))
        self._events.append((beat, 1, bytes([0x90 | channel, note, strength])))
        self._events.append((beat + beats, 0, bytes([0x80 | channel, note, 0])))

    def melody(self, channel: int, bar: int, notes: str, strength: float, up: int = 0) -> None:
        beat = bar * 4.0
        for word in notes.split():
            name, length = word.split(":")
            if name != "-":
                self.note(channel, beat, pitch(name) + up, float(length) * 0.92, strength, 0.01)
            beat += float(length)
        if beat != bar * 4 + 4:
            raise ValueError(f"bar {bar} has not four beats: {notes}")

    def midi(self) -> bytes:
        ticks = 480
        track = b"\0\xff\x51\x03" + int(SECONDS_PER_BEAT * 1e6).to_bytes(3, "big")
        for channel, (instrument, *controls) in INSTRUMENTS.items():
            track += bytes([0, 0xC0 | channel, instrument])
            for control, value in zip((7, 10, 91), controls, strict=True):
                track += bytes([0, 0xB0 | channel, control, value])
        last = 0
        for beat, _, message in sorted(self._events):
            tick = round(beat * ticks)
            track += _variable(tick - last) + message
            last = tick
        track += b"\0\xff\x2f\0"
        head = b"MThd" + struct.pack(">IHHH", 6, 0, 1, ticks)
        return head + b"MTrk" + struct.pack(">I", len(track)) + track


def _variable(number: int) -> bytes:
    """A number as MIDI writes it, seven bits in a byte."""
    found = [number & 0x7F]
    while number := number >> 7:
        found.insert(0, number & 0x7F | 0x80)
    return bytes(found)


def _band(score: Score) -> None:
    for bar, chord in enumerate(CHORDS):
        beat, bass, strings = bar * 4, _bass(chord), _strings(chord)
        if bar == LAST:
            for index, string in enumerate([*strings, strings[1] + 12]):
                score.note(GUITAR, beat + index * 0.05, string, 4, 66)
            score.note(BASS, beat, bass, 4, 80)
            continue
        if bar == QUESTION:
            # Only a clock.
            for tick in range(4):
                score.note(FINGER, beat + tick, 76 if tick % 2 else 81, 0.2, 50)
            continue
        for at, strength, up in STRUM:
            for index, string in enumerate(reversed(strings) if up else strings):
                score.note(GUITAR, beat + at + index * 0.02, string, 0.42, strength, 0.004)
        score.note(BASS, beat, bass, 0.9, 82, 0.01)
        score.note(BASS, beat + 2, bass + (7 if bass < 43 else -5), 0.9, 72, 0.01)
        for half in range(8 if bar >= 1 else 0):
            score.note(DRUMS, beat + half / 2, SHAKER, 0.1, 78 if half % 2 else 64, 0.01)
        for at in (0, 2) if bar >= 4 else ():
            score.note(DRUMS, beat + at, KICK, 0.2, 90)
            score.note(DRUMS, beat + at + 1, CLAP, 0.2, 80)
    for bar in (4, ANSWER, LAST - 3):
        score.note(DRUMS, bar * 4, SPLASH, 2, 74)


def _coin(score: Score, beat: float, low: str, high: str) -> None:
    score.note(COINS, beat, pitch(low), 0.25, 100)
    score.note(COINS, beat + 0.25, pitch(high), 1.5, 112)


def compose(presses: Iterable[float]) -> Score:
    """The whole piece. `presses` are the seconds when the finger touches the phone."""
    score = Score()
    _band(score)
    for bar, notes in MELODY.items():
        score.melody(WHISTLE, bar, notes, 68)
        if bar > LAST - 4:
            score.melody(BELLS, bar, notes, 78, up=12)

    score.melody(BELLS, 0, "D5:.5 D5:.5 -:.5 G5:.5 B5:.5 A5:.5 G5:1", 96, up=12)
    for index, name in enumerate(POINTS):
        second = FIRST_POINT + index * NEXT_POINT
        score.note(BELLS, second / SECONDS_PER_BEAT, pitch(name) + 12, 1.5, 104)

    _coin(score, BONUS * 4 + 1, "B5", "E6")
    _coin(score, SAVED * 4, "A6", "D7")
    _coin(score, SAVED * 4 + 1, "A6", "D7")
    run = ("G5", "A5", "B5", "D6", "E6", "G6", "A6", "B6", "D7")
    for index, name in enumerate(run):
        score.note(BELLS, INTEREST * 4 + index / 4, pitch(name), 0.5, 84 + 4 * index)
    score.melody(BELLS, QUESTION, "-:1 E5:.5 A5:.5 C6:1 -:1", 84, up=12)
    for index, name in enumerate(("G5", "B5", "D6", "G6", "B6", "D7", "G7")):
        score.note(BELLS, ANSWER * 4 + index / 8, pitch(name), 1, 100)
    score.note(BELLS, LAST * 4, pitch("G6"), 4, 90)

    for second in presses:
        score.note(FINGER, second / SECONDS_PER_BEAT, 84, 0.2, 105)
    return score


def write_music(target: Path, presses: Iterable[float]) -> None:
    """Play the music into a WAV file; needs FluidSynth and the sounds."""
    sounds = next((path for path in SOUNDS if path.is_file()), None)
    if sounds is None:
        raise FileNotFoundError(f"FluidR3_GM.sf2 is missing, see CONTRIBUTING.md: {SOUNDS}")
    score = target.with_suffix(".mid")
    score.write_bytes(compose(presses).midi())
    quiet = ("-ni", "-q", "-r", "48000", "-g", "0.6")
    play = ["fluidsynth", *quiet, "-F", target, sounds, score]
    subprocess.run(play, check=True, stdout=subprocess.DEVNULL)  # noqa: S603 - fixed command
