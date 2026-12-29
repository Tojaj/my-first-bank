"""The short video about the app for the README and the website, made by `make demo-video`.

The sample family of the guides uses the real app, and this module photographs whole pages. Then
demo_video.html shows them in a phone beside a text, and every frame of it is a picture for ffmpeg.
"""

import json
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from playwright.sync_api import Page

from domain.clock import FakeClock
from persistence.models import Envelope, Profile
from tests.browser.conftest import NewContext, press, sign_in
from tests.browser.demo_music import FIRST_POINT, NEXT_POINT
from tests.browser.guide_pictures import (
    CZECH,
    DEPOSITS,
    ENGLISH,
    FIRST_DAY,
    Family,
    save_for_weeks,
    set_up_bank,
)
from tests.browser.picture import FONTS, WIDTH
from tests.integration.test_settlement import WEEK

STAGE = Path(__file__).with_name("demo_video.html")
HEIGHT = 800
FRAMES_PER_SECOND = 30

type Point = tuple[float, float]


@dataclass(frozen=True)
class Text:
    """What stands beside the phone."""

    title: str
    line: str
    points: tuple[str, ...] = ()
    # Small print under the rest.
    note: str = ""


@dataclass(frozen=True)
class Script:
    """The video in one language."""

    family: Family
    # What the simulator has to answer, because a text below repeats it.
    answer: str
    # Of the website: small in a corner, and large at the end.
    address: str
    texts: tuple[Text, ...]


SCRIPTS = (
    Script(
        ENGLISH,
        "in 8 weeks",
        "tojaj.github.io/my-first-bank/en",
        (
            Text(
                "Teach your children how to handle money",
                "An app for parents who want to teach their children to:",
                (
                    "know the value of money",
                    "plan a budget",
                    "wait for what they want",
                    "understand compound interest",
                    "decide for themselves",
                ),
            ),
            Text(
                "Every wish has its own envelope",
                "You create and name the envelopes yourself, such as a Lego castle or summer camp.",
            ),
            Text(
                "You decide where the money goes",
                "Annie has brought 200 Kč and wants to put 150 Kč of it towards the castle.*",
                note="* The remaining 50 Kč goes to the default envelope, Savings, by itself.",
            ),
            Text(
                "Parents can add a bonus",
                "Here it's 0.50 Kč for every 1 Kč Annie puts in. "
                "Each envelope can have its own bonus.",
            ),
            Text("Interest is added every week", "Parents pay it and choose how high it is."),
            Text(
                "An overview of every crown",
                "What Annie put in, what her parents added and what the interest brought.",
            ),
            Text(
                "“When will I have it?”",
                "The savings simulator has the answer: "
                "with 50 Kč a week, the castle is hers in 8 weeks.",
            ),
            Text(
                "My First Bank",
                "Runs on your own server at home. Free, open source and without ads.",
            ),
        ),
    ),
    Script(
        CZECH,
        "za 8 týdnů",
        "tojaj.github.io/my-first-bank/cs",
        (
            Text(
                "Naučte děti zacházet s penězi",
                "Aplikace pro rodiče, kteří chtějí své děti naučit:",
                (
                    "znát hodnotu peněz",
                    "plánovat rozpočet",
                    "odložit spotřebu",
                    "rozumět složenému úročení",
                    "samostatně se rozhodovat",
                ),
            ),
            Text(
                "Každé přání má svou obálku",
                "Obálky si zakládáte a pojmenováváte sami, třeba Lego hrad nebo letní tábor.",
            ),
            Text(
                "Kam peníze půjdou, je na vás",
                "Anička přinesla 200 Kč a 150 Kč z nich chce dát na hrad.*",
                note="* Zbylých 50 Kč se samo uloží do výchozí obálky Spoření.",
            ),
            Text(
                "Rodiče mohou přidat bonus",
                "Tady 0,50 Kč ke každé 1 Kč, kterou Anička vloží. "
                "Každá obálka může mít svůj bonus.",
            ),
            Text(
                "Úroky se připisují každý týden",
                "Platí je rodiče a sami určují, jak budou vysoké.",
            ),
            Text(
                "Přehled o každé koruně",
                "Kolik Anička vložila, kolik přidali rodiče a kolik přinesly úroky.",
            ),
            Text(
                "„Kdy na to budu mít?“",
                "Odpoví simulátor budoucnosti: s 50 Kč týdně bude hrad její za 8 týdnů.",
            ),
            Text(
                "Dětská Rodičovská Banka",
                "Běží na vašem domácím serveru. Zdarma, bez reklam a s otevřeným kódem.",
            ),
        ),
    ),
)


@dataclass(frozen=True)
class Scene:
    """A page shown for some seconds, while it scrolls from `start` to `end`."""

    page: str
    seconds: float
    text: int  # index in Script.texts
    start: float = 0
    end: float = 0
    # How it replaces the page before: "push", "fade", or at once.
    change: str = ""
    # Where a finger presses at the end, from the top of the page.
    press: Point | None = None


@dataclass
class Camera:
    """Takes pictures of whole pages into a directory."""

    page: Page
    directory: Path

    def take(self, name: str) -> None:
        # At the top, where the sticky header does not cover anything.
        self.page.evaluate("() => { scrollTo(0, 0); return document.fonts.ready; }")
        self.page.screenshot(
            path=self.directory / f"{name}.png", full_page=True, animations="disabled"
        )

    def middle(self, selector: str) -> Point:
        box = self.page.locator(selector).bounding_box()
        if box is None:
            raise LookupError(f"not visible: {selector}")
        down = self.page.evaluate("scrollY")
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2 + down

    def scroll_to(self, y: float) -> float:
        """How far to scroll so that `y` is in the lower part of the phone."""
        longest = self.page.evaluate("document.documentElement.scrollHeight") - HEIGHT
        return max(0, min(y - HEIGHT + 90, longest))


def _deposit(camera: Camera, child: str, castle: str) -> list[Scene]:
    page = camera.page
    enter = "main a.act[href$='/deposit']"
    page.goto(child)
    camera.take("unlocked")
    scenes = [Scene("unlocked", 2.5, 2, change="fade", press=camera.middle(enter))]

    press(page, enter)
    camera.take("empty")
    scenes.append(Scene("empty", 1, 2, change="push", press=camera.middle("main [name=total]")))
    page.fill("main [name=total]", "200")
    camera.take("total")
    parts = "main label:has([name=into][value=parts])"
    scenes.append(Scene("total", 1.5, 2, end=150, press=camera.middle(parts)))
    page.check("main [name=into][value=parts]")
    camera.take("parts")
    amount = f"main [name=part_{castle}]"
    scenes.append(Scene("parts", 1, 2, start=150, end=500, press=camera.middle(amount)))
    page.fill(amount, "150")
    camera.take("amount")
    review = "main button[value=review]"
    place = camera.middle(review)
    scenes.append(Scene("amount", 2, 2, 500, camera.scroll_to(place[1]), press=place))

    press(page, review)
    camera.take("summary")
    confirm = "main button[value=confirm]"
    place = camera.middle(confirm)
    scenes.append(Scene("summary", 6, 3, 0, camera.scroll_to(place[1]), "push", place))
    press(page, confirm)
    # Without the message that the deposit was saved.
    page.goto(child)
    camera.take("saved")
    return [*scenes, Scene("saved", 2, 3, change="push")]


def _simulator(camera: Camera, castle: str, script: Script) -> list[Scene]:
    page, calculate = camera.page, "main form button.primary"
    page.goto(f"/envelopes/{castle}/simulator")
    page.fill("main [name=deposit]", "50")
    camera.take("question")
    place = camera.middle(calculate)
    press(page, calculate)
    camera.take("answer")
    if script.answer not in (text := page.inner_text("#result")):
        raise ValueError(f"the text of the video says {script.answer!r}, the app says {text!r}")
    return [Scene("question", 2, 6, change="push", press=place), Scene("answer", 4, 6)]


def take_scenes(
    new_context: NewContext, clock: FakeClock, script: Script, directory: Path
) -> list[Scene]:
    """Use the app and keep its pages. Needs `server` without a bank, and the parent `eva`."""
    page = new_context(
        viewport={"width": WIDTH, "height": HEIGHT},
        locale=script.family.locale,
        device_scale_factor=2,
        reduced_motion="reduce",
    ).new_page()
    camera = Camera(page, directory)
    lock = "form[action='/lock'] button"

    clock.set(FIRST_DAY)
    set_up_bank(clock)
    # In the app, because it names the first envelope in the language of the page.
    sign_in(page)
    page.goto("/children/new")
    page.fill("main [name=name]", script.family.child)
    press(page, "main form button.primary")
    save_for_weeks(clock, script.family)
    child = f"/children/{Profile.objects.get().id}"
    castle = Envelope.objects.get(name=script.family.castle).id
    sign_in(page)
    page.goto(child)
    press(page, ".new-interest button")
    press(page, lock)
    page.goto(child)
    camera.take("first")
    scenes = [Scene("first", 8, 0), Scene("first", 4, 1, end=150)]
    sign_in(page)
    scenes += _deposit(camera, child, castle)

    clock.set(FIRST_DAY + (len(DEPOSITS) + 1) * WEEK)
    sign_in(page)
    page.goto(child)
    camera.take("interest")
    place = camera.middle(f"main a[href='/envelopes/{castle}']")
    scenes.append(Scene("interest", 3, 4, change="fade"))
    scenes.append(Scene("interest", 1, 4, end=camera.scroll_to(place[1]), press=place))

    page.goto(f"/envelopes/{castle}")
    camera.take("envelope")
    sources = camera.middle("main .sheet:has(.half)")[1] - HEIGHT / 2
    chart = camera.middle("main .sheet:has(svg.chart)")[1] - HEIGHT / 2
    scenes.append(Scene("envelope", 1, 5, change="push"))
    scenes.append(Scene("envelope", 3, 5, end=sources))
    scenes.append(Scene("envelope", 2, 5, start=sources, end=chart))
    scenes += _simulator(camera, castle, script)

    press(page, lock)
    page.goto(child)
    camera.take("last")
    return [*scenes, Scene("last", 8, 7, change="fade")]


def presses(scenes: list[Scene]) -> list[float]:
    """The seconds when the finger is on the phone, a quarter before the page changes."""
    found, second = [], 0.0
    for scene in scenes:
        second += scene.seconds
        if scene.press:
            found.append(second - 0.25)
    return found


class Stage:
    """The page that draws the video at any moment."""

    def __init__(
        self, new_context: NewContext, script: Script, scenes: list[Scene], directory: Path
    ) -> None:
        shutil.copy(STAGE, directory)
        for font in FONTS.glob("*.woff2"):
            shutil.copy(font, directory)
        self.seconds = sum(scene.seconds for scene in scenes)
        self._page = new_context(
            viewport={"width": 1280, "height": 720}, device_scale_factor=1.5
        ).new_page()
        self._page.goto((directory / STAGE.name).as_uri())
        story = {
            "scenes": [asdict(scene) for scene in scenes],
            "texts": [asdict(text) for text in script.texts],
            "address": script.address,
            "points": [FIRST_POINT, NEXT_POINT],
        }
        self._page.evaluate(f"start({json.dumps(story)})")

    def draw(self, second: float) -> bytes:
        self._page.evaluate("second => draw(second)", second)
        return self._page.screenshot(type="jpeg", quality=95)


def _ffmpeg(*arguments: str | Path) -> list[str | Path]:
    return ["ffmpeg", "-v", "error", "-y", *arguments]


def write_video(stage: Stage, music: Path, target: Path, language: str) -> None:
    """The video, its first picture, and a smaller animation that GitHub plays in a README."""
    video = target / f"demo-{language}.mp4"
    ending = f"afade=t=out:st={stage.seconds - 1}:d=1"
    encode = _ffmpeg(
        *("-f", "image2pipe", "-c:v", "mjpeg", "-r", str(FRAMES_PER_SECOND), "-i", "-"),
        *("-i", music, "-af", f"loudnorm=I=-18:TP=-2:LRA=9,{ending}", "-ar", "48000"),
        *("-c:a", "aac", "-b:a", "96k", "-t", str(stage.seconds)),
        *("-c:v", "libx264", "-preset", "veryslow", "-tune", "animation", "-crf", "30"),
        *("-pix_fmt", "yuv420p"),
        *("-movflags", "+faststart", video),
    )
    frames = round(stage.seconds * FRAMES_PER_SECOND)
    with subprocess.Popen(encode, stdin=subprocess.PIPE) as process:  # noqa: S603 - fixed command
        assert process.stdin is not None
        for frame in range(frames):
            process.stdin.write(stage.draw(frame / FRAMES_PER_SECOND))
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, encode)
    webp = ("-c:v", "libwebp_anim", "-quality", "60")
    poster = target / f"poster-{language}.webp"
    subprocess.run(_ffmpeg("-ss", "7", "-i", video, "-frames:v", "1", *webp, poster), check=True)  # noqa: S603 - fixed command
    if language == "en":
        smaller = ("-vf", "fps=10,scale=830:-2:flags=lanczos", *webp, "-loop", "0")
        subprocess.run(_ffmpeg("-i", video, *smaller, target / "demo-en.webp"), check=True)  # noqa: S603 - fixed command
