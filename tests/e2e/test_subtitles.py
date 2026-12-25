"""Offline tests for the subtitle timing in `e2e/subtitles.py`."""

import pytest
from subtitles import (
    Cue,
    Narration,
    SubtitleError,
    cue_seconds,
    cue_table,
    hold_seconds,
    place_cues,
    render_srt,
    wrap_cue,
)


def test_words_set_the_duration():
    assert cue_seconds("een twee drie vier vijf") == pytest.approx(2.5)


def test_characters_set_the_duration():
    assert cue_seconds("a" * 26) == pytest.approx(2.5)


def test_short_text_lasts_one_second():
    assert cue_seconds("Klaar") == pytest.approx(1.0)


def test_long_text_is_refused():
    with pytest.raises(SubtitleError):
        cue_seconds(" ".join(["wel"] * 17))


def test_line_is_broken_at_42_characters():
    assert wrap_cue(f"{'a' * 40} b {'c' * 5}") == f"{'a' * 40} b\nccccc"


def test_third_line_is_refused():
    with pytest.raises(SubtitleError):
        wrap_cue(" ".join(["woordje"] * 12))


@pytest.mark.parametrize("text", ["a" * 43, "", "   "])
def test_unusable_text_is_refused(text):
    with pytest.raises(SubtitleError):
        wrap_cue(text)


def test_hold_adds_up_the_cues():
    assert hold_seconds(("Klaar", "een twee drie vier vijf")) == pytest.approx(3.5)


def test_cues_follow_segments():
    cues = place_cues([Narration(seconds=5, texts=("Klaar", "Klaar")), Narration(seconds=4, texts=("Klaar",))])

    assert [(c.start, c.end) for c in cues] == [(0, 1), (1, 2), (5, 6)]


def test_segment_of_exact_length_is_accepted():
    cues = place_cues([Narration(seconds=2, texts=("Klaar", "Klaar"))])

    assert cues[-1].end == pytest.approx(2.0)


def test_segment_too_short_is_refused():
    with pytest.raises(SubtitleError):
        place_cues([Narration(seconds=1.5, texts=("Klaar", "Klaar"))])


def test_placing_refuses_a_third_line():
    with pytest.raises(SubtitleError):
        place_cues([Narration(seconds=10, texts=(" ".join(["woordje"] * 12),))])


def test_cue_must_end_after_it_starts():
    with pytest.raises(ValueError, match="end"):
        Cue(text="Klaar", start=2, end=2)


def test_srt_format():
    assert render_srt([Cue(text="Klaar", start=61.5, end=62.5)]) == "1\n00:01:01,500 --> 00:01:02,500\nKlaar\n"


def test_srt_numbers_and_wraps_cues():
    cues = [Cue(text="Klaar", start=0, end=1), Cue(text=f"{'a' * 40} bbbb", start=3599.9996, end=3602)]

    assert render_srt(cues) == (
        f"1\n00:00:00,000 --> 00:00:01,000\nKlaar\n\n2\n01:00:00,000 --> 01:00:02,000\n{'a' * 40}\nbbbb\n"
    )


def test_table_shows_limits():
    cues = [Cue(text="een twee drie vier vijf", start=0, end=2.5), Cue(text="Klaar", start=2.5, end=3)]

    assert cue_table(cues) == (
        "| Nr | Duur (s) | Woorden | Minimale spreektijd (s) | Tekens per seconde | Binnen de grenzen |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| 1 | 2,5 | 5 | 2,0 | 9,2 | ja |\n"
        "| 2 | 0,5 | 1 | 0,4 | 10,0 | nee |\n"
    )


@pytest.mark.parametrize(
    ("text", "end"),
    [
        ("Klaar", 8),
        ("een twee drie vier vijf", 2.4),
        (" ".join(["woordje"] * 12), 7),
    ],
)
def test_table_marks_a_broken_limit(text, end):
    assert cue_table([Cue(text=text, start=0, end=end)]).endswith("| nee |\n")
