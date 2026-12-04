"""The one URL and handle parser: every accepted spelling of a link, a post and a @username."""

import pytest

from social_kit.core import links
from social_kit.core.errors import InvalidRequest

INSTAGRAM = ("instagram.com",)
INSTAGRAM_POSTS = ("p", "reel", "reels", "tv")
THREADS = ("threads.net", "threads.com")


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("https://www.instagram.com/p/DA1bC2dE3fG/", "DA1bC2dE3fG"),
        ("https://instagram.com/p/DA1bC2dE3fG", "DA1bC2dE3fG"),
        ("http://instagram.com/p/DA1bC2dE3fG/", "DA1bC2dE3fG"),
        ("instagram.com/p/DA1bC2dE3fG", "DA1bC2dE3fG"),
        ("www.instagram.com/p/DA1bC2dE3fG/", "DA1bC2dE3fG"),
        ("m.instagram.com/p/DA1bC2dE3fG/", "DA1bC2dE3fG"),
        ("web.instagram.com/p/DA1bC2dE3fG/", "DA1bC2dE3fG"),
        ("WWW.Instagram.COM/p/DA1bC2dE3fG/", "DA1bC2dE3fG"),
        ("https://www.instagram.com/reel/C-x_Y1z2AbC/", "C-x_Y1z2AbC"),
        ("https://www.instagram.com/reels/C-x_Y1z2AbC/", "C-x_Y1z2AbC"),
        ("https://www.instagram.com/tv/B8x_Y1z2AbC/", "B8x_Y1z2AbC"),
        ("https://www.instagram.com/p/DA1bC2dE3fG/?igsh=MWZ0eXN6&utm_source=ig_web_copy_link", "DA1bC2dE3fG"),
        ("https://www.instagram.com/p/DA1bC2dE3fG/#comments", "DA1bC2dE3fG"),
        ("https://www.instagram.com/language_ranch/p/DA1bC2dE3fG/", "DA1bC2dE3fG"),
        ("https://www.instagram.com/language_ranch/reel/C-x_Y1z2AbC/", "C-x_Y1z2AbC"),
        ("  https://www.instagram.com/p/DA1bC2dE3fG/  ", "DA1bC2dE3fG"),
    ],
)
def test_a_post_link_gives_its_code(text, code):
    assert links.post_code(text, sites=INSTAGRAM, kinds=INSTAGRAM_POSTS) == code


@pytest.mark.parametrize(
    "text",
    [
        "DA1bC2dE3fG",
        "17900000000000001",
        "https://www.instagram.com/language_ranch/",
        "https://www.instagram.com/stories/language_ranch/3300000000000000000/",
        "https://www.threads.net/@language_ranch/post/DA1bC2dE3fG",
        "https://www.instagram.com/p/",
        "https://[broken/p/DA1bC2dE3fG",
    ],
)
def test_anything_else_is_not_a_post_link(text):
    assert links.post_code(text, sites=INSTAGRAM, kinds=INSTAGRAM_POSTS) is None


@pytest.mark.parametrize(
    "text",
    [
        "@language_ranch",
        "language_ranch",
        " @language_ranch ",
        "https://www.instagram.com/language_ranch/",
        "instagram.com/language_ranch",
        "m.instagram.com/language_ranch?hl=en",
        "https://www.threads.net/@language_ranch",
        "threads.com/@language_ranch",
        "https://www.threads.com/@language_ranch/",
    ],
)
def test_a_handle_with_or_without_at_or_as_a_profile_link_gives_the_username(text):
    assert links.username(text, sites=INSTAGRAM + THREADS) == "language_ranch"


def test_a_username_keeps_its_dots_and_case_is_folded():
    assert links.username("@Language.Ranch_2", sites=INSTAGRAM) == "language.ranch_2"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "@",
        "@bad name",
        "@no/slash",
        "https://www.instagram.com/p/DA1bC2dE3fG/",
        "https://www.facebook.com/language_ranch",
        "https://www.instagram.com/",
    ],
)
def test_anything_else_is_not_a_handle(text):
    with pytest.raises(InvalidRequest):
        links.username(text, sites=INSTAGRAM)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "m.facebook.com/permalink.php?story_fbid=2&id=1&story_fbid=9",
            (["permalink.php"], {"story_fbid": "2", "id": "1"}),
        ),
        ("https://web.facebook.com/x/videos/3/#top", (["x", "videos", "3"], {})),
        ("https://www.instagram.com/p/DA1bC2dE3fG/", None),
        ("not a link", None),
    ],
    ids=["query-first-wins", "fragment-dropped", "other-site", "text"],
)
def test_link_parts_are_path_segments_and_the_first_of_each_query_parameter(text, expected):
    assert links.parts(text, sites=("facebook.com",)) == expected
