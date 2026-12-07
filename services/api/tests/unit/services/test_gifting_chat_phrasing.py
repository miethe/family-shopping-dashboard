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
