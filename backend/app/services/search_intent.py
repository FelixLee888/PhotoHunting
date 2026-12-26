"""Private natural-language query planning. Models return filters, never SQL."""
from __future__ import annotations

import json
import re
import time
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator


class SearchContext(BaseModel):
    model_config = ConfigDict(extra="ignore")
    subject_query: str = Field(default="", max_length=300)
    location: str | None = Field(default=None, max_length=120)
    media_type: Literal["image", "video"] | None = None
    date_from: date | None = None
    date_to: date | None = None

    @model_validator(mode="after")
    def dates_in_order(self):
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("Reversed date range")
        return self


SUBJECT_SYNONYMS = {
    "cat": ["cat", "cats", "kitten", "kittens", "feline"],
    "dog": ["dog", "dogs", "puppy", "puppies", "canine"],
    "diving": ["diving", "dive", "diver", "divers", "scuba", "snorkeling", "snorkelling", "underwater"],
    "hiking": ["hiking", "hike", "trek", "trekking", "trail"],
    "beach": ["beach", "beaches", "shore", "seaside"],
    "gray": ["gray", "grey"],
    "sailing": ["sailing", "sailboat", "yacht", "yachting"],
    "sea": ["sea", "seas", "ocean", "oceans", "seawater"],
}
# Appearance introduced with "in" is not geography ("cats in black color").
COLORS = r"(?:black|white|grey|gray|red|orange|yellow|green|blue|purple|pink|brown|golden|silver|beige|ginger|tabby)"
COLOR_PHRASE = rf"{COLORS}(?:\s*(?:and|&|-)\s*{COLORS})*(?:\s+colou?r(?:s|ed)?)?"
APPEARANCE = re.compile(rf"\b(?:in|of)\s+({COLOR_PHRASE})(?=\s+(?:in|from|at|during)\b|[.,!?]*\s*$)", re.I)

# Generic visual settings are subjects, not literal city/place names.
# Match complete phrases only so named places such as "Red Sea" stay intact.
SCENE_NOUNS = r"(?:sea|ocean|beach|pool|swimming pool|forest|woods|park|garden|snow|mountains?)"
SCENE_LOCATION = re.compile(rf"(?:(?:the|a|an)\s+)?({SCENE_NOUNS})", re.I)
SCENE_PHRASE = re.compile(
    rf"\b(?:in|at|on|by|near)\s+(?:(?:the|a|an)\s+)?({SCENE_NOUNS})"
    rf"(?=\s+(?:in|from|at|during)\b|[.,!?]*\s*$)",
    re.I,
)


def normalize_scenes(intent: SearchContext, query: str) -> SearchContext:
    scenes = [match[1] for match in SCENE_PHRASE.finditer(query)]
    if intent.location:
        scene = SCENE_LOCATION.fullmatch(intent.location.strip())
        if scene:
            scenes.append(scene[1])
            intent.location = None
    subject = intent.subject_query
    for scene in dict.fromkeys(value.lower() for value in scenes):
        if not re.search(rf"(?<!\w){re.escape(scene)}(?!\w)", subject, re.I):
            subject += " " + scene
    intent.subject_query = " ".join(subject.split())[:300]
    return intent


def color_terms(text: str) -> list[str]:
    return list(dict.fromkeys(re.findall(rf"\b{COLORS}\b", text.lower())))


def normalize_appearance(intent: SearchContext, query: str) -> SearchContext:
    # Retain explicit attributes even when a small model omits them or puts them
    # in location. Apply the same guard to model and deterministic fallback plans.
    attributes = [term for match in APPEARANCE.finditer(query) for term in color_terms(match[1])]
    if intent.location and re.fullmatch(COLOR_PHRASE, intent.location.strip(), re.I):
        attributes.extend(color_terms(intent.location))
        intent.location = None
    subject = re.sub(r"\b(?:colou?r(?:s|ed)?|all)\b", " ", intent.subject_query, flags=re.I)
    if attributes:
        # Explicit color replaces contradictory colors hallucinated by the model.
        subject = re.sub(rf"\b{COLORS}\b", " ", subject, flags=re.I)
    for term in dict.fromkeys(attributes):
        if not re.search(rf"\b{re.escape(term)}\b", subject, re.I):
            subject += " " + term
    intent.subject_query = " ".join(subject.split())[:300]
    return intent


FOLLOW_UP = re.compile(r"^(?:only|just|now|instead|also|what about|how about|same|those|these|and)\b", re.I)
NATURAL = re.compile(rf"\b(?:show|find|search for|look for|give me|taken|during|last year|this year)\b|\b(?:photos?|pictures?|images?|videos?)\s+(?:of|in|from|with)|\b(?:in|from)\s+[A-Za-z]|\b(?:19|20)\d{{2}}\b|\b{COLORS}\b", re.I)


@lru_cache(maxsize=1)
def geography():
    rows = json.loads((Path(__file__).parents[1]/"data/search-geography.json").read_text())["countries"]
    aliases = {}
    continents = {}
    extras = {"United States of America": ["USA", "US", "United States", "America"],
              "United Kingdom": ["UK", "Britain", "Great Britain", "England", "Scotland", "Wales"],
              "China": ["Mainland China"], "Hong Kong S.A.R.": ["Hong Kong", "Hongkong"],
              "Macao S.A.R": ["Macau", "Macao"], "South Korea": ["Korea", "Republic of Korea"]}
    for row in rows:
        names = list(dict.fromkeys([row["name"], *row["aliases"], *extras.get(row["name"], [])]))
        for name in names:
            aliases[name.casefold()] = names
        continents.setdefault(row["continent"].casefold(), []).extend(names)
    continents["asia"].extend(["Hong Kong", "Macau", "Macao", "Taiwan"])
    continents["america"] = continents.get("north america", []) + continents.get("south america", [])
    continents["americas"] = continents["america"]
    continents["australasia"] = continents.get("oceania", [])
    continents["south east asia"] = ["Thailand", "Vietnam", "Viet Nam", "Cambodia", "Laos", "Myanmar", "Burma", "Malaysia", "Singapore", "Indonesia", "Philippines", "Brunei", "East Timor", "Timor-Leste"]
    continents["southeast asia"] = continents["south east asia"]
    return aliases, continents


def location_filters(location: str | None):
    if not location:
        return [], None
    key = location.strip().casefold()
    aliases, continents = geography()
    if key in continents:
        return list(dict.fromkeys(n.casefold() for n in continents[key])), None
    if key in aliases:
        return list(dict.fromkeys(n.casefold() for n in aliases[key])), None
    # Unknown named locations remain literal city/place filters, never guessed GPS.
    return [], location


def subject_groups(subject: str) -> list[list[str]]:
    groups = []
    seen = set()
    for token in re.findall(r"[^\W_]+", subject.lower(), re.UNICODE):
        if token in {"of", "and", "the", "a", "an", "with", "my", "photos", "photo", "images", "image", "pictures", "videos"}:
            continue
        root = next((key for key, values in SUBJECT_SYNONYMS.items() if token in values), token)
        if root in seen:
            continue
        seen.add(root)
        groups.append(SUBJECT_SYNONYMS.get(root, [token]))
    return groups[:12]


ANIMAL_COLOR_ADJECTIVES = (
    r"small|large|little|cute|fluffy|furry|domestic|persian|siamese|"
    r"shorthaired|longhaired|colou?red|young|baby|tiny|big"
)
ANIMAL_PARTITIVE_GUARDS = (
    r"(?<!of the )(?<!of a )(?<!on the )(?<!on a )(?<!under the )(?<!under a )"
    r"(?<!behind the )(?<!behind a )(?<!next to the )(?<!next to a )"
    r"(?<!in front of the )(?<!in front of a )(?<!near the )(?<!near a )"
    r"(?<!beside the )(?<!beside a )(?<!below the )(?<!above the )(?<!inside the )"
    r"(?<!around the )(?<!by the )(?<!at the )(?<!with the )(?<!to the )"
)
ANIMAL_DEPICTION_NOUNS = (
    r"silhouettes?|figurines?|statues?|sculptures?|"
    r"plush|plushies?|dolls?|puppets?|drawings?|"
    r"paintings?|illustrations?|stickers?|"
    r"murals?|posters?|logos?|designs?|patterns?|"
    r"prints?|graphics?|decals?|cutouts?|toys?|"
    r"faces(?!\s+(?:the|a|an|toward|towards|away|up|down|camera)\b)"
)
ANIMAL_DEPICTION_TARGETS = (
    r"shirt|t-?shirts?|tees?|sweatshirt|hoodie|sweater|jumper|dress|blouse|"
    r"jacket|coat|cards?|labels?|signs?|bottles?|mug|cup|cover|page|paper|poster|"
    r"magnet|keychain"
)
ANIMAL_DEPICTION_SCENE = (
    r"silhouettes?|figurines?|statues?|sculptures?|(?:plush|plushie)s?|"
    r"needle-felted|felted|dolls?|puppets?|drawings?|paintings?|"
    r"illustrations?|stickers?|murals?|posters?|"
    r"stuffed\s+(?:animals?|toys?|cats?)|"
    r"ceramic\s+(?:cats?|figurines?|statues?|sculptures?)"
)


def _animal_color_groups(groups: list[list[str]]):
    colors = [group for group in groups if any(re.fullmatch(COLORS, term) for term in group)]
    animals = [group for group in groups if any(term in {"cat", "dog"} for term in group)]
    return colors, animals


def animal_color_patterns(groups: list[list[str]]) -> list[str]:
    """Require descriptive color-to-animal relations, not scene-wide cooccurrence.

    Conservative matching: unbound tags, OCR, clothing, body parts and background
    colors do not prove an animal's color. Unknown animal colors therefore do not
    match.
    """
    colors, animals = _animal_color_groups(groups)
    if not colors or not animals:
        return []
    palette = "|".join(re.escape(term) for group in colors for term in group)
    modifiers = rf"(?:{ANIMAL_COLOR_ADJECTIVES}|{palette}|and)"
    patterns = []
    for animal in animals:
        noun = "(?:" + "|".join(map(re.escape, animal)) + ")"
        for group in colors:
            color = "(?:" + "|".join(map(re.escape, group)) + ")"
            # For a single requested color, exclude mixed-color prefixes/tails.
            guard = r"(?<!and )(?<!& )(?<!/)(?<!-)" if len(colors) == 1 else ""
            tail = rf"(?!\s*(?:and|&|/|-)\s*{COLORS})" if len(colors) == 1 else ""
            prefix = rf"{guard}\b{color}(?:\s+(?:{modifiers})){{0,4}}\s+{noun}\b"
            # 'cat is white', 'cat with white fur'; avoid 'nose of the cat is white'
            # and other partitive or scene descriptions.
            copula = (
                rf"{ANIMAL_PARTITIVE_GUARDS}\b{noun}\s+(?:(?:which|that)\s+)?"
                rf"(?:is|are|was|were)\s+(?:mostly\s+|completely\s+|entirely\s+)?"
                rf"(?:in\s+)?{color}(?:\s+colou?r)?\b{tail}"
            )
            one_of = rf"\bone of (?:the )?(?:two |three |four |five )?{noun}\s+(?:is|are)\s+{color}\b{tail}"
            has = rf"\b{noun}\s+(?:has|have|with)\s+{color}\s+(?:fur|hair|coat)\b"
            possessive = rf"\b{noun}(?:'s|s')\s+(?:fur|hair|coat)\s+(?:is|are)\s+{color}\b{tail}"
            coat_of = rf"\b(?:fur|hair|coat)\s+of\s+the\s+{noun}\s+(?:is|are)\s+{color}\b{tail}"
            patterns.append(r"(?i)(?:" + "|".join([prefix, copula, one_of, has, possessive, coat_of]) + ")")
    return patterns


def animal_color_exclusions(groups: list[list[str]]) -> list[str]:
    """Reject captions where the color-animal phrase describes a depiction.

    Signs, clothing graphics, figurines and statues are not photos of a
    black/white/etc. animal. Keep sentences that merely mention an unrelated
    garment or decoration; only attach the exclusion to the color phrase.
    """
    colors, animals = _animal_color_groups(groups)
    if not colors or not animals:
        return []
    palette = "|".join(re.escape(term) for group in colors for term in group)
    modifiers = rf"(?:{ANIMAL_COLOR_ADJECTIVES}|{palette}|and)"
    patterns = []
    for animal in animals:
        noun = "(?:" + "|".join(map(re.escape, animal)) + ")"
        for group in colors:
            color = "(?:" + "|".join(map(re.escape, group)) + ")"
            phrase = rf"\b{color}(?:\s+(?:{modifiers})){{0,4}}\s+{noun}\b"
            attached = (
                rf"{phrase}(?:\s+(?:{ANIMAL_DEPICTION_NOUNS})\b"
                rf"|\s+on\s+it\b"
                rf"|\s+on\s+(?:(?:the|a|an|her|his|their)\s+)?(?:{ANIMAL_DEPICTION_TARGETS})\b)"
            )
            nearby = (
                rf"{phrase}[^.!?]*\b(?:{ANIMAL_DEPICTION_SCENE})\b"
                rf"|\b(?:{ANIMAL_DEPICTION_SCENE})\b[^.!?]*{phrase}"
                rf"|\b(?:{ANIMAL_DEPICTION_SCENE})\b[^.!?]*[.!?]\s*[^.!?]*{phrase}"
                rf"|{phrase}[^.!?]*[.!?]\s*[^.!?]*\b(?:{ANIMAL_DEPICTION_SCENE})\b"
            )
            alternatives = [attached, nearby]
            if len(colors) == 1:
                # A single-color request should not match an explicitly
                # mixed-color animal description elsewhere in the caption.
                mixed_pair = rf"(?:{color}\s*(?:and|&|/|-)\s*{COLORS}|{COLORS}\s*(?:and|&|/|-)\s*{color})"
                mixed = (
                    rf"\b{mixed_pair}(?:\s+(?:{ANIMAL_COLOR_ADJECTIVES}|{COLORS}|and)){{0,3}}\s+{noun}\b"
                    rf"|\b{noun}\s+(?:(?:which|that)\s+)?(?:is|are|was|were)\s+"
                    rf"(?:mostly\s+|completely\s+|entirely\s+)?(?:in\s+)?{mixed_pair}\b"
                )
                alternatives.append(mixed)
            patterns.append(r"(?i)(?:" + "|".join(alternatives) + ")")
    return patterns


def rule_intent(query: str, previous: SearchContext | None, today: date) -> SearchContext:
    follow = bool(previous and FOLLOW_UP.search(query))
    context = previous.model_copy(deep=True) if follow else SearchContext()
    text = APPEARANCE.sub(lambda match: match[1], query.strip())
    years = re.search(r"\b((?:19|20)\d{2})(?:\s*(?:to|through|–|-)\s*((?:19|20)\d{2}))?\b", text)
    if years:
        first, last = sorted([int(years[1]), int(years[2] or years[1])])
        context.date_from, context.date_to = date(first, 1, 1), date(last, 12, 31)
        text = text[:years.start()] + text[years.end():]
    elif re.search(r"\b(last|this) year\b", text, re.I):
        year = today.year - (1 if re.search(r"last year", text, re.I) else 0)
        context.date_from, context.date_to = date(year, 1, 1), date(year, 12, 31)
        text = re.sub(r"\b(?:last|this) year\b", "", text, flags=re.I)
    text = re.sub(r"\b(?:during|taken|in|from)\s*$", "", text, flags=re.I).strip()
    # Leave scene words in the subject before extracting trailing geography:
    # "in the sea in Thailand" -> "sea in Thailand".
    text = SCENE_PHRASE.sub(lambda match: match[1], text)
    loc = re.search(r"\b(?:in|from|at)\s+([A-Za-z][A-Za-z .'-]*?)\s*$", text, re.I)
    if loc:
        context.location = loc[1].strip(" .")
        text = text[:loc.start()]
    if re.search(r"\bvideos?\b", text, re.I):
        context.media_type = "video"
    elif re.search(r"\b(?:photos?|images?|pictures?)\b", text, re.I):
        context.media_type = "image"
    text = re.sub(r"^(?:show|find|give|search|look)(?:\s+(?:me|for|my|all|some|the))*\s*", "", text, flags=re.I)
    text = re.sub(r"^(?:only|just|now|instead|also|what about|how about|same|those|these|and)\s*", "", text, flags=re.I)
    text = re.sub(r"\b(?:photos?|images?|pictures?|videos?|taken|during|in|from|of|please|only|latest|newest|oldest|first)\b", " ", text, flags=re.I)
    text = " ".join(text.split()).strip(" .,?!")
    if text or not follow:
        context.subject_query = text[:300]
    return normalize_scenes(normalize_appearance(context, query), query)


@lru_cache(maxsize=512)
def _interpret(query: str, context_json: str, today_iso: str, endpoint: str, timeout: float, cache_window: int = 0):
    previous = SearchContext.model_validate_json(context_json) if context_json else None
    fallback = rule_intent(query, previous, date.fromisoformat(today_iso))
    if endpoint:
        try:
            response = httpx.post(endpoint, json={"query": query, "context": previous.model_dump(mode="json") if previous else None,
                                                 "today": today_iso}, timeout=httpx.Timeout(timeout, connect=1))
            response.raise_for_status()
            raw = str(response.json()["output"])
            raw = raw.rsplit("</think>", 1)[-1].strip()
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
            parsed = SearchContext.model_validate_json(raw)
            # Explicit, unambiguous geography/dates/type from the local parser win.
            if fallback.location:
                parsed.location = fallback.location
            if fallback.date_from:
                parsed.date_from, parsed.date_to = fallback.date_from, fallback.date_to
            if fallback.media_type:
                parsed.media_type = fallback.media_type
            parsed = normalize_appearance(parsed, query)
            return parsed.model_dump(mode="json"), "local-qwen3-1.7b"
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            pass
    return fallback.model_dump(mode="json"), "local-rules"


def resolve_search(request, settings):
    query = request.query.strip()
    if not getattr(settings, "natural_search_enabled", True) or not query or not (NATURAL.search(query) or FOLLOW_UP.search(query)):
        return request, None, None, None
    context_json = request.search_context.model_dump_json() if request.search_context else ""
    data, parser = _interpret(query[:1000], context_json, date.today().isoformat(),
                              getattr(settings, "search_intent_endpoint", ""),
                              getattr(settings, "search_intent_timeout_seconds", 6.0), int(time.time() // 300))
    intent = normalize_scenes(SearchContext.model_validate(data), query)
    # A model may repeat the location inside the subject for bare/terse
    # requests ("Japan food of 2018" -> subject "Japan food", location "Japan").
    # Keep the structured location filter and remove the repeated place name
    # so it is not also required to appear in captions/tags.
    if intent.location and intent.subject_query:
        location = intent.location.strip()
        if location:
            stripped = re.sub(rf"(?i)(?<!\w){re.escape(location)}(?!\w)", " ", intent.subject_query)
            stripped = re.sub(r"\s+", " ", stripped).strip(" ,.-")
            stripped = re.sub(r"^(?:in|at|from|of)\s+|\s+(?:in|at|from|of)$", "", stripped, flags=re.I).strip()
            intent.subject_query = stripped
    effective = request.model_copy(deep=True)
    effective.query = intent.subject_query
    effective.media_type = request.media_type or intent.media_type
    effective.date_from = request.date_from or intent.date_from
    effective.date_to = request.date_to or intent.date_to
    if not request.country and not request.countries and not request.city:
        effective.countries, effective.city = location_filters(intent.location)
    effective._subject_groups = subject_groups(intent.subject_query)
    pieces = ["Photos" if effective.media_type == "image" else "Videos" if effective.media_type == "video" else "Photos and videos"]
    if intent.subject_query:
        pieces.append(intent.subject_query)
    if request.country or request.city or intent.location:
        pieces.append(request.country or request.city or intent.location)
    if effective.date_from or effective.date_to:
        pieces.append(f"{effective.date_from or 'any date'} – {effective.date_to or 'now'}")
    return effective, intent, " · ".join(pieces), parser
