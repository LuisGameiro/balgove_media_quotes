"""Speaker attribution: export propagation, labelled byline fallback, extraction."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from media_quotes.adapters.quote_extractor import extract_quotes, normalise_speaker_name
from media_quotes.models import ExportQuoteRecord
from media_quotes.processing.export import quote_record
from media_quotes.processing.verification import _attribution_ok
from media_quotes.text_utils import attribution_label

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((ROOT / "data/quotes.schema.json").read_text(encoding="utf-8"))


def _record(*, speaker: str = "", speaker_resolved: bool = False) -> ExportQuoteRecord:
    return quote_record(
        quote_id="Q-20261001-0001",
        quote_text_original="sample quote text long enough to be extracted",
        source_id="bbc",
        source_name="BBC News",
        source_tier=1,
        source_country_region="United Kingdom",
        source_type="publicly funded",
        rights_status="license_held",
        access_mode="public_rss_permitted",
        discovery_method="rss",
        claim_only=False,
        original_reporting_flag="first-hand",
        source_language="en",
        publication_date="2026-10-01",
        article_name="Story",
        article_author="Jane Reporter",
        article_url="https://example.invalid/a",
        extraction_date="2026-10-02T00:00:00Z",
        section_id="war_intensity",
        is_obsolete=False,
        content_hash="0" * 64,
        verification={
            "verbatim_match": True,
            "metadata_verified": True,
            "method": "sha256_substring_match_v1",
            "verified_at": "2026-10-02T00:00:00Z",
        },
        speaker=speaker,
        speaker_resolved=speaker_resolved,
    )


def test_export_carries_speaker_and_resolution_flag() -> None:
    record = _record(speaker="Minister Claire Dubois", speaker_resolved=True)
    assert record.speaker == "Minister Claire Dubois"
    assert record.speaker_resolved is True
    assert _record().speaker_resolved is False


def test_export_with_speaker_flag_validates_against_frozen_schema() -> None:
    record = _record(speaker="Sharon Graham", speaker_resolved=True)
    jsonschema.validate(record.model_dump(mode="json"), SCHEMA)


@pytest.mark.parametrize(
    ("speaker", "byline", "expected"),
    [
        ("Sharon Graham", "Jane Reporter", "Sharon Graham"),
        ("", "Jane Reporter", "Jane Reporter (byline; speaker not verified)"),
        ("", "", ""),
    ],
)
def test_attribution_label_labels_byline_fallback(speaker: str, byline: str, expected: str) -> None:
    assert attribution_label(speaker, byline) == expected


def test_extract_quotes_recognises_auxiliary_attribution() -> None:
    text = (
        "The union's general secretary Sharon Graham has said the government could end up "
        "“shooting itself in the foot” if it makes the wrong decision."
    )
    spans = extract_quotes(text)
    assert len(spans) == 1
    assert spans[0]["speaker"] == "Sharon Graham"
    assert "has said" in spans[0]["attribution_span"]


@pytest.mark.parametrize(
    "text",
    [
        "Published “Air defences will be delivered this winter,” said He at the briefing.",
        "“Air defences will be delivered this winter,” Hertfordshire Police said today.",
        "“Air defences will be delivered this winter,” said SSEN in a statement.",
        "“Air defences will be delivered this winter,” It told reporters today.",
    ],
)
def test_extract_quotes_rejects_non_person_attribution(text: str) -> None:
    spans = extract_quotes(text)
    assert spans
    assert all(not (span.get("speaker") or "").strip() for span in spans)


def test_extract_quotes_recognises_speaker_first_attribution() -> None:
    text = (
        "“Air defences will be delivered this winter,” "
        "Defence Minister Andrii Kovalenko said at the briefing."
    )
    spans = extract_quotes(text)
    assert spans[0]["speaker"] == "Defence Minister Andrii Kovalenko"


def test_extract_quotes_recognises_attribution_across_relative_clause() -> None:
    text = (
        "US envoy Jared Kushner said a prisoner exchange was expected. "
        + ("Background detail. " * 20)
        + "In an interview, Kushner, who is also US President Donald Trump's son-in-law, "
        'said the "goal of the trilateral talks was to accomplish a big humanitarian '
        'prisoner exchange."'
    )
    spans = extract_quotes(text)

    assert len(spans) == 1
    assert spans[0]["speaker"] == "Kushner"
    assert normalise_speaker_name(spans[0]["speaker"], text) == "Jared Kushner"


def test_extract_quotes_resolves_prefix_pronoun_to_named_speaker() -> None:
    text = (
        "Hungarian Prime Minister Peter Magyar and Ukrainian President Volodymyr Zelenskyy "
        'visited Uzhhorod. Magyar described his visit as a "historic day" in a Facebook post. '
        'Before the ceremony, he said: "I bring with me the solidarity of the Hungarian '
        'people. We stand with Ukraine against the Russian aggressor."'
    )
    spans = extract_quotes(text)

    assert len(spans) == 1
    assert spans[0]["quote_text"] == (
        "I bring with me the solidarity of the Hungarian people. "
        "We stand with Ukraine against the Russian aggressor."
    )
    assert spans[0]["speaker"] == "Magyar"
    assert normalise_speaker_name(spans[0]["speaker"], text) == "Peter Magyar"


def test_extract_quotes_chooses_closest_prefix_attribution() -> None:
    """A later 'According to Jane Doe' wins over the earlier 'John Smith said'."""
    text = (
        "John Smith said the delegation had arrived. According to Jane Doe, "
        '"the humanitarian corridor will open tomorrow morning."'
    )
    spans = extract_quotes(text)

    assert len(spans) == 1
    assert spans[0]["speaker"] == "Jane Doe"


def test_extract_quotes_does_not_inherit_speaker_after_new_subject() -> None:
    """A pronoun cue must not carry the first quote's speaker past a new subject."""
    text = (
        '"The talks were productive," Jared Kushner said. '
        + ("The delegation reviewed unrelated regional reports. " * 8)
        + "Angela Merkel met the delegation on Tuesday. "
        + '"We are not going to decide anything without agreement," he said.'
    )
    spans = extract_quotes(text)

    assert len(spans) == 2
    assert spans[0]["speaker"] == "Jared Kushner"
    assert not spans[1]["speaker"]


def test_extract_quotes_prefers_closest_suffix_attribution() -> None:
    text = (
        '"First quote is long enough," says Jared Kushner. '
        "Later, Kushner, who is also the president's son-in-law, said "
        '"Second quote is also long enough."'
    )
    spans = extract_quotes(text)

    assert spans[0]["speaker"] == "Jared Kushner"


def test_extract_quotes_reuses_explicit_conjoined_attribution() -> None:
    text = (
        'Xi said both countries would "move forward steadily and boldly" and that the '
        'relationship was "stable as a mountain, unshaken by storms".'
    )
    spans = extract_quotes(text)

    assert len(spans) == 2
    assert spans[0]["speaker"] == "Xi"
    assert spans[1]["speaker"] == "Xi"


def test_extract_quotes_accepts_explicit_organisation_attribution() -> None:
    text = (
        'This prompted "temporary aviation and maritime restrictions" around the area, '
        "Finnish border officials said."
    )
    spans = extract_quotes(text)

    assert len(spans) == 1
    assert spans[0]["speaker"] == "Finnish border officials"


def test_extract_quotes_does_not_reuse_a_prior_quotes_speaker() -> None:
    """A wide prefix must not attribute a second quote to the first quote's speaker."""
    text = 'Alice Smith said, "First quote is long enough." "Second quote is also long enough."'
    spans = extract_quotes(text)
    assert len(spans) == 2
    assert spans[0]["speaker"] == "Alice Smith"
    assert not spans[1]["speaker"]


def test_extract_quotes_rejects_month_abbreviation_as_speaker() -> None:
    text = '"Deliveries are still delayed," Zelensky said Nov. 25.'
    spans = extract_quotes(text)

    assert len(spans) == 1
    assert spans[0]["speaker"] == "Zelensky"


def test_extract_quotes_prefers_speaker_before_reporter_outlet() -> None:
    text = '"The threat environment is rising," Streeting told Today.'
    spans = extract_quotes(text)

    assert len(spans) == 1
    assert spans[0]["speaker"] == "Streeting"


def test_extract_quotes_recognises_saying_attribution() -> None:
    text = (
        'Klitschko saying shortly after that the city had suffered "damage to critical '
        'infrastructure systems" and disruption to heating.'
    )
    spans = extract_quotes(text)

    assert len(spans) == 1
    assert spans[0]["speaker"] == "Klitschko"


def test_speaker_normalisation_does_not_expand_into_byline() -> None:
    text = '"Deliveries continue," says Jared Kushner\n\nMerve Aydogan\n\n26 November 2026'

    assert normalise_speaker_name("Kushner", text) == "Jared Kushner"


def test_speaker_normalisation_expands_across_single_newline() -> None:
    text = (
        "Officials described the talks as productive. "
        "Jared\nKushner told reporters the deal was close."
    )

    assert normalise_speaker_name("Kushner", text) == "Jared Kushner"


def test_speaker_normalisation_strips_roles_and_expands_short_names() -> None:
    assert (
        normalise_speaker_name(
            "Republican Senator John Curtis",
            "Republican Senator John Curtis said the leaders were not friends.",
        )
        == "John Curtis"
    )
    assert (
        normalise_speaker_name("Xi", "Xi Jinping said the talks were productive.") == "Xi Jinping"
    )
    assert (
        normalise_speaker_name("Streeting", "Wes Streeting said the threat was rising.")
        == "Wes Streeting"
    )
    assert (
        normalise_speaker_name("Putin", "Vladimir Putin said the meeting was useful.")
        == "Vladimir Putin"
    )
    assert normalise_speaker_name("Finnish border officials", "") == "Finnish border officials"
    assert (
        normalise_speaker_name(
            "Finland", "The Finnish defence ministry said the vessel was damaged."
        )
        == "Finnish Defence Ministry"
    )


@pytest.mark.parametrize(
    ("name", "article_text", "expected"),
    [
        ("Zelenskyy", "Zelenskyy Says the ceasefire remains fragile.", "Zelenskyy"),
        (
            "Zelenskyy",
            "Zelenskyy Says the ceasefire remains fragile. Volodymyr Zelenskyy told reporters.",
            "Volodymyr Zelenskyy",
        ),
        (
            "Biden",
            "President Biden said the talks were productive. Joe Biden told reporters the same.",
            "Joe Biden",
        ),
    ],
)
def test_speaker_normalisation_skips_headline_verbs_and_role_prefixed_matches(
    name: str, article_text: str, expected: str
) -> None:
    assert normalise_speaker_name(name, article_text) == expected


def test_speaker_normalisation_preserves_published_zelensky_spelling() -> None:
    text = (
        '"Additional air defence systems will arrive before winter," '
        "President Volodymyr Zelensky said in Kyiv."
    )
    assert normalise_speaker_name("Zelensky", text) == "Volodymyr Zelensky"
    mixed = text + " Volodymyr Zelenskyy told reporters later."
    assert normalise_speaker_name("Zelensky", mixed) == "Volodymyr Zelenskyy"


def test_verification_rejects_cue_plus_two_capitalised_words() -> None:
    """A cue and adjacent capitalized words are not an explicit attribution."""
    assert not _attribution_ok(
        context="The minister met Alice Smith at the briefing.",
        near_text="The minister met Alice Smith at the briefing",
        speaker="",
        author="",
        attribution_span="",
        quote="a valid long enough quote string for this check",
    )
