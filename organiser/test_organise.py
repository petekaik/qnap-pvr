#!/usr/bin/env python3
"""Tests for organise.py. Run: python3 test_organise.py"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import organise as org


def test_sim():
    a = "Bender ryhtyy selvittämään"
    b = "Bender ryhtyi selvittämäänkään"
    score = org.sim(a, b)
    assert score > 0.6, score
    assert org.sim(a, a) == 1.0
    assert org.sim("", "jotain") == 0.0
    assert org.sim(a, "Leela ja Fry ostavat kanavan") == 0.0


def test_choose_numbered():
    cands = [
        {"id": 10, "s": 3, "e": 8, "fi_name": "X", "fi_overview": "",
         "en_name": "", "en_overview": ""},
        {"id": 11, "s": 3, "e": 9, "fi_name": "Y", "fi_overview": "",
         "en_name": "", "en_overview": ""},
    ]
    cand, reason = org.choose_episode("guide text", 3, 8, cands)
    assert reason == "numbered", reason
    assert cand["id"] == 10


def test_choose_scored():
    text = "Bender ryhtyy selvittämään"
    cands = [
        {"id": 21, "s": 2, "e": 1, "fi_name": "Selvitys",
         "fi_overview": "Bender ryhtyi selvittämään ja katosi jäljetön.",
         "en_name": "", "en_overview": ""},
        {"id": 22, "s": 2, "e": 2, "fi_name": "Avaruus",
         "fi_overview": "Leela ja Fry ostavat avaruusaluksen huutokaupasta.",
         "en_name": "", "en_overview": ""},
    ]
    cand, reason = org.choose_episode(text, None, None, cands)
    assert reason == "scored", reason
    assert cand["id"] == 21


def test_choose_margin_rejected():
    text = "Bender ryhtyy selvittämään"
    cands = [
        {"id": 31, "s": 1, "e": 5, "fi_name": "",
         "fi_overview": "Bender ryhtyy selvittämään tapausta.",
         "en_name": "", "en_overview": ""},
        {"id": 32, "s": 1, "e": 6, "fi_name": "",
         "fi_overview": "Bender ryhtyy selvittämään uutta tapausta.",
         "en_name": "", "en_overview": ""},
    ]
    cand, reason = org.choose_episode(text, None, None, cands)
    assert cand is None, cand
    assert "uncertain" in reason and "best=" in reason, reason


def test_choose_empty():
    cand, reason = org.choose_episode("x", None, None, [])
    assert cand is None and reason == "no episodes"


def test_sanitize():
    assert org.sanitize('Evil: Characters?*<>|"Path\\') == "Evil Characters Path"
    assert org.sanitize("Dot. ") == "Dot"
    assert org.sanitize("Möikki   Möikki") == "Möikki Möikki"


def test_show_from():
    assert org.show_from(None, None, "Futurama_(S)") == "Futurama"
    assert org.show_from(None, None, "Uutisvuoto_(12)") == "Uutisvuoto"
    assert org.show_from(None, None, "Elokuva:_Nalle_Puh_(16)-") == "Nalle Puh"
    assert org.show_from({"title": {"fin": "Prisma"}}, None, "junk") == "Prisma"
    assert org.show_from(None, {"showtitle": "Bones"}, "Bones") == "Bones"


def test_text_from():
    entry = {"description": None, "subtitle": "Jakso 8/22."}
    assert org.text_from(entry, None, "Futurama_-_Bender-ryhtyy") == "Jakso 8/22."
    assert org.text_from(None, None, "Futurama_-_Bender-ryhtyy-selvitt") == \
        "Bender ryhtyy selvitt"


def test_parse_season_episode():
    assert org.parse_season_episode("Kausi 4, 4/12. Akvarelli.", "") == (4, 4)
    assert org.parse_season_episode("Kausi 31. Jakso 7-22.", "") == (31, 7)
    assert org.parse_season_episode("", "Kausi 1, 3/4.") == (1, 3)
    assert org.parse_season_episode("Futurama", "S03E08") == (3, 8)


def test_dest_for_episode():
    got = org.dest_for_episode("/media/library", "Futurama", "1999",
                               {"s": 3, "e": 8, "en_name": "Name",
                                "fi_name": "Nimi"})
    assert got == ("Shows/Futurama (1999)/Season 03/"
                   "Futurama (1999) - S03E08 - Name.mp4"), got
    got = org.dest_for_episode(None, "Futurama", "1999",
                               {"s": 1, "e": 2, "en_name": "", "fi_name": "Nimi"})
    assert got == ("Shows/Futurama (1999)/Season 01/"
                   "Futurama (1999) - S01E02 - Nimi.mp4"), got


if __name__ == "__main__":
    test_sim()
    test_choose_numbered()
    test_choose_scored()
    test_choose_margin_rejected()
    test_choose_empty()
    test_sanitize()
    test_show_from()
    test_text_from()
    test_parse_season_episode()
    test_dest_for_episode()
    print("OK")
