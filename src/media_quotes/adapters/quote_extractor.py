"""Multi-format quote detection, speaker attribution and topic-aware section inference."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from ..text_utils import normalise_text

if TYPE_CHECKING:
    from ..topics import TopicPack

__all__ = [
    "UKRAINE_WAR_KEYWORDS",
    "extract_quotes",
    "infer_section",
    "is_topic_relevant",
    "is_ukraine_war_relevant",
    "valid_speaker_name",
]


def extract_quotes(
    text: str,
    *,
    require_ukraine_topic: bool = False,
    topic_pack: TopicPack | None = None,
    require_topic: bool = False,
) -> list[dict[str, Any]]:
    """Public alias for _extract_quotes."""
    return _extract_quotes(
        text,
        require_ukraine_topic=require_ukraine_topic,
        topic_pack=topic_pack,
        require_topic=require_topic,
    )


# Match curly quotes (“...”), straight quotes ("..."), or guillemets («...» / „...“)
_QUOTE_RE = re.compile(
    r"(?:\u201c((?:(?!\n\s*\n)[^\u201d\"]){20,4000})[\u201d\"]"
    r'|(?<!\w)"((?:(?!\n\s*\n)[^"]){20,4000})"(?!\w)'
    r"|[\u00ab]((?:(?!\n\s*\n)[^\u00bb]){20,4000})[\u00bb]"
    r"|[\u201e]((?:(?!\n\s*\n)[^\u201c\u201d]){20,4000})[\u201c\u201d])"
)

_ATTRIBUTION_VERBS = (
    r"said|says|has said|have said|had said|told|tells|has told|saying"
    r"|added|adds|claimed|claims|argued|argues|insisted|emphasised|emphasized"
    r"|stated|notes|noted|warned|announced|stressed|explained|declared|reported|replied|described"
    r"|[Aa]ccording to|заявив|заявила|сказав|сказала|зазначив|зазначила|повідомив|наголосив"
)
_NAME_TOKEN = (
    r"[A-Z\u0410-\u042f\u0404\u0406\u0407\u0490]"  # noqa: S105 - name regex
    r"[A-Za-z\u0410-\u044f\u0404\u0454\u0406\u0456\u0407\u0457\u0490\u0491'-]+"
)
_SPEAKER_NAME = rf"({_NAME_TOKEN}(?:\s+{_NAME_TOKEN}){{0,3}})"
_SPEAKER_ROLE_PREFIXES = (
    "Republican Senator",
    "Democratic Senator",
    "Finnish Prime Minister",
    "German Chancellor",
    "Defence Minister",
    "Defence Secretary",
    "Energy Secretary",
    "Foreign Minister",
    "Kremlin spokesman",
    "Prime Minister",
    "Chancellor",
    "Senator",
    "Minister",
    "President",
    "Dame",
)
_ROLE_PREFIX_WORDS = frozenset(prefix.casefold() for prefix in _SPEAKER_ROLE_PREFIXES)
# A single wrapped line may separate name tokens; a blank line (byline) may not.
_NAME_GAP = r"(?:[ \t]*\n[ \t]*|[ \t]+)"

# 1) Verb-first: "said Volodymyr Zelenskyy", "according to Denys Shmyhal".
# Bare dashes are deliberately excluded: page furniture such as "- Published" was being
# captured as a speaker. Dashed role attributions are reported as unknowns instead.
_ATTRIBUTION_VERB_FIRST_RE = re.compile(rf"(?:{_ATTRIBUTION_VERBS})\s+{_SPEAKER_NAME}")

# 2) Speaker-first: "Volodymyr Zelenskyy said", "President Biden told", "Dmytro Kuleba stated"
_ATTRIBUTION_SPEAKER_FIRST_RE = re.compile(rf"{_SPEAKER_NAME}\s+(?:{_ATTRIBUTION_VERBS})\b")

# A relative clause may separate the named speaker from the attribution verb:
# "Kushner, who is also the president's son-in-law, said ...".
_ATTRIBUTION_RELATIVE_CLAUSE_RE = re.compile(
    rf"{_SPEAKER_NAME},\s+(?:who|which)\b[^,.;!?]{{0,200}},\s+"
    rf"(?:{_ATTRIBUTION_VERBS})\b"
)

# Explicit organisation attributions may contain lowercase descriptors, e.g.
# "Finnish border officials said". Proper-noun organisations such as "Police" still
# pass through valid_speaker_name's non-person veto.
_ATTRIBUTION_ORG_RE = re.compile(
    rf"({_NAME_TOKEN}(?:\s+[a-z][A-Za-z'-]+){{0,3}}\s+"
    rf"(?:officials|authority|ministry|department|agency|force|forces|service|council|"
    rf"court|company|group|union|party|commission|bank|office|police))\s+"
    rf"(?:{_ATTRIBUTION_VERBS})\b"
)

# Fallback section keywords for default ukraine-war topic when no TopicPack is passed.
_SECTION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "war_intensity": (
        "offensive",
        "shelling",
        "fighting",
        "front line",
        "casualt",
        "strike",
        "drone",
        "missile",
    ),
    "international_support": (
        "support",
        "air defence",
        "partners",
        "aid",
        "assistance",
        "coalition",
        "package",
    ),
    "peace_initiatives": (
        "ceasefire",
        "negotiation",
        "talks",
        "peace",
        "halt in strikes",
        "diploma",
        "summit",
    ),
    "sanctions": ("sanction", "restriction", "enforcement", "dual-use", "embargo", "asset freeze"),
    "resources": (
        "ammunition",
        "production",
        "personnel",
        "supplies",
        "budget",
        "mobilisation",
        "defense industry",
    ),
}

UKRAINE_WAR_KEYWORDS: tuple[str, ...] = (
    # English terms
    "ukraine",
    "ukrainian",
    "kyiv",
    "kiev",
    "russia",
    "russian",
    "moscow",
    "putin",
    "zelenskiy",
    "zelensky",
    "kremlin",
    "donbas",
    "donetsk",
    "luhansk",
    "kharkiv",
    "kherson",
    "zaporizhzhia",
    "crimea",
    "kursk",
    "black sea",
    "odesa",
    "front line",
    "frontline",
    "air defence",
    "interceptor",
    "drone",
    "missile",
    "shahed",
    "shelling",
    "ceasefire",
    "mobilisation",
    "artillery",
    "ammunition",
    # Ukrainian terms
    "україна",
    "українськ",
    "київ",
    "росія",
    "російськ",
    "москва",
    "путін",
    "зеленськ",
    "кремль",
    "донбас",
    "донеччин",
    "луганськ",
    "харків",
    "херсон",
    "запоріжж",
    "крим",
    "курськ",
    "чорне море",
    "одеса",
    "фронт",
    "ппо",
    "перехоплювач",
    "шахед",
    "обстріл",
    "ракета",
    "дрон",
    "перемир'я",
    "мобілізація",
    "артилерія",
    "боєприпас",
    # Russian terms
    "украина",
    "украинск",
    "киев",
    "россия",
    "российск",
    "москва",
    "путин",
    "зеленск",
    "кремль",
    "донбасс",
    "перемирие",
    "боеприпас",
)


def is_ukraine_war_relevant(
    text: str,
    *,
    title: str = "",
    url: str = "",
) -> bool:
    """Check if an article, headline, URL, or quote belongs to the Russia-Ukraine war domain."""
    combined = f"{url} {title} {text}".lower()
    return any(keyword in combined for keyword in UKRAINE_WAR_KEYWORDS)


def is_topic_relevant(
    text: str,
    *,
    topic_pack: TopicPack | None = None,
    title: str = "",
    url: str = "",
    tags: Sequence[str] = (),
) -> bool:
    """Check topic relevance using ``topic_pack`` when supplied, else default Ukraine-war rules."""
    if topic_pack is not None:
        return topic_pack.is_relevant(text, title=title, url=url, tags=tags)
    return is_ukraine_war_relevant(text, title=title, url=url)


def infer_section(text: str, *, topic_pack: TopicPack | None = None) -> str:
    """Deterministic fallback section assignment for unlabelled quotes."""
    if topic_pack is not None:
        return topic_pack.infer_section(text)
    lowered = text.lower()
    for section_id, keywords in _SECTION_KEYWORDS.items():
        for keyword in keywords:
            if len(keyword) <= 4 and " " not in keyword:
                if re.search(rf"\b{re.escape(keyword)}\b", lowered):
                    return section_id
            else:
                if keyword in lowered:
                    return section_id
    return "other"


def _match_quote_group(match: re.Match[str]) -> tuple[str, int, int]:
    """Return (inner_quote_text, start_offset, end_offset) for whichever quote delimiter matched."""
    for group_idx in (1, 2, 3, 4):
        val = match.group(group_idx)
        if val is not None:
            return val, match.start(group_idx), match.end(group_idx)
    return "", match.start(), match.end()


_NON_PERSON_TOKENS = frozenset(
    {
        # Pronouns and determiners are never speakers.
        "he",
        "she",
        "it",
        "they",
        "we",
        "you",
        "i",
        "him",
        "her",
        "them",
        "us",
        "his",
        "hers",
        "its",
        "their",
        "this",
        "that",
        "these",
        "those",
        # Page furniture mistaken for names near a quote.
        "published",
        "updated",
        "posted",
        "reading",
        "advertisement",
        "sponsored",
        "caption",
        "photo",
        "image",
        "video",
        "newsletter",
        "subscribe",
        "live",
        "analysis",
        "opinion",
        "editorial",
        "report",
        # Organisations, places and state actors are not the quoted individual.
        "police",
        "council",
        "department",
        "agency",
        "company",
        "companies",
        "ltd",
        "inc",
        "corp",
        "group",
        "union",
        "party",
        "ministry",
        "government",
        "army",
        "navy",
        "force",
        "forces",
        "service",
        "services",
        "authority",
        "commission",
        "bank",
        "court",
        "office",
        "russia",
        "russian",
        "ukraine",
        "ukrainian",
        "belarus",
        "china",
        "chinese",
        "america",
        "american",
        "britain",
        "british",
        "nato",
        "europe",
        "european",
        "world",
        "reuters",
        "bbc",
        "guardian",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "jan",
        "feb",
        "mar",
        "apr",
        "jun",
        "jul",
        "aug",
        "sep",
        "sept",
        "oct",
        "nov",
        "dec",
    }
)
# Capitalised verbs/headline furniture must not be expanded into a personal name.
_EXPANSION_STOPWORDS = _NON_PERSON_TOKENS | frozenset(
    {
        "said",
        "says",
        "saying",
        "told",
        "tells",
        "added",
        "adds",
        "claimed",
        "claims",
        "argued",
        "argues",
        "insisted",
        "insists",
        "emphasised",
        "emphasized",
        "emphasises",
        "emphasizes",
        "stated",
        "notes",
        "noted",
        "warned",
        "warns",
        "announced",
        "stressed",
        "explained",
        "explains",
        "declared",
        "declares",
        "reported",
        "reports",
        "replied",
        "replies",
    }
)


def valid_speaker_name(name: str) -> bool:
    """Reject pronouns, page furniture, organisations and acronym-only captures."""
    cleaned = name.strip()
    tokens = cleaned.casefold().split()
    if not tokens or any(token in _NON_PERSON_TOKENS for token in tokens):
        return False
    if any(token.endswith("'s") for token in tokens):
        return False
    return not re.fullmatch(r"[A-Z]{2,}", cleaned)


def normalise_speaker_name(name: str, article_text: str = "") -> str:
    """Strip explicit roles and expand unambiguous short names from the article."""
    cleaned = " ".join(name.split())
    for prefix in _SPEAKER_ROLE_PREFIXES:
        if cleaned.casefold().startswith(prefix.casefold() + " "):
            cleaned = cleaned[len(prefix) :].strip()
    tokens = cleaned.split()
    if len(tokens) > 1 and any(token.islower() for token in tokens[1:]):
        return cleaned  # explicit organisation attribution
    if article_text and len(tokens) == 1 and tokens[0].casefold() not in _EXPANSION_STOPWORDS:
        short_token = tokens[0]
        short = re.escape(short_token)
        first_name = re.search(
            rf"\b{short}{_NAME_GAP}([A-Z][a-z]+(?:-[A-Z][a-z]+)?)\b", article_text
        )
        if first_name and first_name.group(1).casefold() not in _EXPANSION_STOPWORDS:
            cleaned = f"{short_token} {first_name.group(1)}"
        else:
            for match in re.finditer(
                rf"\b([A-Z][a-z]+(?:{_NAME_GAP}[A-Z][a-z]+){{0,2}}){_NAME_GAP}{short}\b",
                article_text,
            ):
                candidate = match.group(1)
                for prefix in _SPEAKER_ROLE_PREFIXES:
                    if candidate.casefold().startswith(prefix.casefold() + " "):
                        candidate = candidate[len(prefix) :].strip()
                if (
                    candidate
                    and candidate.casefold() not in _ROLE_PREFIX_WORDS
                    and candidate.casefold() != short_token.casefold()
                    and not any(
                        token.casefold() in _EXPANSION_STOPWORDS for token in candidate.split()
                    )
                ):
                    cleaned = f"{candidate} {short_token}"
                    break
    if cleaned.casefold() in {
        "volodymyr zelensky",
        "volodymyr zelenskyy",
        "volodymyr zelenskiy",
    }:
        # Keep the spelling the article actually published; an explicit-name check
        # downstream compares against the article text, so canonicalising it hides
        # the only name the reader can verify. Mixed spellings stay ambiguous.
        variants: dict[str, str] = {}
        for match in re.finditer(
            rf"\bVolodymyr{_NAME_GAP}(?:Zelensky|Zelenskyy|Zelenskiy)\b",
            article_text,
            re.IGNORECASE,
        ):
            full_name = " ".join(match.group(0).split())
            variants.setdefault(full_name.casefold(), full_name)
        return next(iter(variants.values())) if len(variants) == 1 else "Volodymyr Zelenskyy"
    if cleaned.casefold() == "finland" and re.search(
        r"\bFinnish defence ministry\b", article_text, re.I
    ):
        return "Finnish Defence Ministry"
    return cleaned


def _valid_speaker(match: re.Match[str]) -> bool:
    return valid_speaker_name(match.group(1))


def _find_attribution(prefix: str, suffix: str) -> tuple[str | None, str]:
    """Search suffix then prefix for verb-first or speaker-first attribution."""
    suffix_matches: list[re.Match[str]] = (
        list(_ATTRIBUTION_SPEAKER_FIRST_RE.finditer(suffix))
        + list(_ATTRIBUTION_RELATIVE_CLAUSE_RE.finditer(suffix))
        + list(_ATTRIBUTION_ORG_RE.finditer(suffix))
        + list(_ATTRIBUTION_VERB_FIRST_RE.finditer(suffix))
    )
    for match in sorted(suffix_matches, key=lambda item: item.start()):
        if _valid_speaker(match):
            return match.group(1), match.group(0)
    prefix_matches: list[re.Match[str]] = (
        list(_ATTRIBUTION_SPEAKER_FIRST_RE.finditer(prefix))
        + list(_ATTRIBUTION_RELATIVE_CLAUSE_RE.finditer(prefix))
        + list(_ATTRIBUTION_ORG_RE.finditer(prefix))
        + list(_ATTRIBUTION_VERB_FIRST_RE.finditer(prefix))
    )
    valid_prefix = [match for match in prefix_matches if _valid_speaker(match)]
    if valid_prefix:
        closest = max(valid_prefix, key=lambda match: match.end())
        return closest.group(1), closest.group(0)
    return None, ""


def _extract_quotes(
    text: str,
    *,
    require_ukraine_topic: bool = False,
    topic_pack: TopicPack | None = None,
    require_topic: bool = False,
) -> list[dict[str, Any]]:
    """Find attributed, quoted spans in article text with exact offsets into that text."""
    enforce_topic = require_topic or require_ukraine_topic
    default_section = topic_pack.default_section if topic_pack is not None else "other"
    found: list[dict[str, Any]] = []
    matches = list(_QUOTE_RE.finditer(text))
    for index, match in enumerate(matches, start=1):
        quote_text, q_start, q_end = _match_quote_group(match)
        if not normalise_text(quote_text):
            continue
        section_id = infer_section(quote_text, topic_pack=topic_pack)
        if (
            enforce_topic
            and section_id == default_section
            and not is_topic_relevant(quote_text, topic_pack=topic_pack)
        ):
            continue
        # Never let an attribution cross a neighbouring quote: a speaker cue for a
        # previous (or following) quote must not be reused for this one.
        clause_start = matches[index - 2].end() if index > 1 else 0
        clause_end = matches[index].start() if index < len(matches) else len(text)
        suffix = text[match.end() : min(clause_end, match.end() + 240)]
        prefix = text[max(clause_start, match.start() - 240) : match.start()]
        speaker, attr_span = _find_attribution(prefix, suffix)
        if not speaker:
            prefix_pronoun = re.search(
                rf"\b(?:he|she|they)\s+(?:{_ATTRIBUTION_VERBS})\b\s*:?\s*$", prefix, re.I
            )
            if prefix_pronoun:
                speaker, _named_attr = _find_attribution(prefix[: prefix_pronoun.start()], "")
                attr_span = prefix_pronoun.group(0) if speaker else ""
        if not speaker and found:
            between = text[int(found[-1]["char_end"]) : match.start()]
            if re.search(
                r"\b(?:and that|adding that|but said|and added)\b", between, re.I
            ) and not re.search(r"[.!?]\s+[A-Z]", between):
                speaker = str(found[-1].get("speaker") or "") or None
                attr_span = str(found[-1].get("attribution_span") or "")
        found.append(
            {
                "quote_text": quote_text,
                "char_start": q_start,
                "char_end": q_end,
                "dom_path": f"text://span[{index}]",
                "speaker": speaker,
                "attribution_span": attr_span,
                "section_id": section_id,
            }
        )
    return found
