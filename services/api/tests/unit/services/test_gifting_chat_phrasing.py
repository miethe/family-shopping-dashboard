import pytest

from app.services.gifting_chat import group_name_matches, parse


@pytest.mark.parametrize(
    "phrase",
    [
        "Who still needs something?",
        "Who still needs a gift?",
        "Who else do we still need to shop for?",
        "Who still needs gifts?",
    ],
)
def test_gap_question(phrase):
    assert parse(phrase).kind == "read"


@pytest.mark.parametrize(
    ("phrase", "kind", "name"),
    [
        ("Add a gift idea: pocket telescope for Taylor", "save_idea", "Taylor"),
        ("We bought a book for Taylor for $12", "record_purchase", "Taylor"),
        ("We need teacher gifts", "plan_recipient", "teacher"),
        ("We need gifts for the grandparents", "plan_recipient", "the grandparents"),
        ("Add recipient Taylor", "plan_recipient", "Taylor"),
    ],
)
def test_familiar_gifting_phrases_do_not_set_a_target(phrase, kind, name):
    intent = parse(phrase)
    assert (intent.kind, intent.recipient, intent.target) == (kind, name, None)


@pytest.mark.parametrize(
    ("stored", "spoken"),
    [
        ("Teachers", "teacher"),
        ("Grandparents", "the grandparents"),
        ("Coaches", "the coaches"),
    ],
)
def test_spoken_group_reference(stored, spoken):
    assert group_name_matches(stored, spoken)
    assert not group_name_matches(stored, "friends")


@pytest.mark.parametrize(
    ("phrase", "kind"),
    [
        ("Add recipient Taylor", "plan_recipient"),
        ("Add Taylor", "plan_recipient"),
        ("Save idea puzzle for Taylor", "save_idea"),
        ("Save idea Jo likes puzzles for Taylor", "save_idea"),
        ("Save idea group game for Taylor", "save_idea"),
        ("Save idea event planner for Taylor", "save_idea"),
        ("Add event Secret Santa on December 20", "create_event"),
        ("Add Taylor to group Teachers", "add_to_group"),
        ("Put Taylor in Teachers", "add_to_group"),
        ("Taylor likes puzzles and tea", "add_interests"),
        ("Add event Secret Santa", "invalid_date"),
        ("Create a new event Secret Santa on December 20", "create_event"),
        ("Add Taylor to the Teachers group", "add_to_group"),
    ],
)
def test_intake_phrases_preserve_gift_and_recipient_meanings(phrase, kind):
    assert parse(phrase).kind == kind


def test_yearless_event_dates_resolve_to_next_date():
    from datetime import date

    from app.services.gifting_chat import parse_event_date

    assert parse_event_date("December 20", date(2026, 12, 15)) == date(2026, 12, 20)
    assert parse_event_date("December 20", date(2026, 12, 21)) == date(2027, 12, 20)
    assert parse_event_date("February 29", date(2026, 12, 21)) == date(2028, 2, 29)
    assert parse_event_date("2027-12-20") == date(2027, 12, 20)


def test_event_name_can_contain_a_place():
    intent = parse("Add event Dinner at Grandma's on 2027-01-02")
    assert (intent.kind, intent.event_name) == ("create_event", "Dinner at Grandma's")
    assert intent.event_date.isoformat() == "2027-01-02"


def test_interest_can_contain_at_and_a_serial_comma():
    intent = parse("Taylor likes looking at birds, tea, and puzzles")
    assert intent.interests == ["looking at birds", "tea", "puzzles"]
    assert intent.event_name is None


@pytest.mark.parametrize(
    "phrase",
    [
        "Add Taylor to group Teachers",
        "Add Taylor to the group Teachers",
        "Add Taylor to the Teachers group",
        "Put Taylor in Teachers",
        "Put Taylor into the Teachers group",
    ],
)
def test_group_phrases_name_the_same_group(phrase):
    intent = parse(phrase)
    assert (intent.kind, intent.recipient, intent.group_name) == (
        "add_to_group",
        "Taylor",
        "Teachers",
    )
