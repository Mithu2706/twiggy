"""Rules about what a user may order. Pure functions: no database, no network.

`dish_allowed` is the single place that decides whether a dish suits a profile.
Everything else (cart, menu, search, preview, the agent) calls it.
"""

import re
from collections import Counter

NO_DIET = "Your profile has no diet set. Set it with PUT /api/profile first."

# Words people use for the dataset's allergen names. A value not listed here is used as typed.
ALLERGEN_ALIASES = {
    "peanuts": {"peanut"},
    "groundnut": {"peanut"},
    "groundnuts": {"peanut"},
    "nut": {"peanut", "tree_nut"},
    "nuts": {"peanut", "tree_nut"},
    "treenut": {"tree_nut"},
    "treenuts": {"tree_nut"},
    "tree_nuts": {"tree_nut"},
    "milk": {"dairy"},
    "lactose": {"dairy"},
    "eggs": {"egg"},
    "soya": {"soy"},
    "soybean": {"soy"},
    "soybeans": {"soy"},
    "wheat": {"gluten"},
    "prawn": {"shellfish"},
    "prawns": {"shellfish"},
    "shrimp": {"shellfish"},
    "crab": {"shellfish"},
}


def _allergen_key(value: str) -> str:
    return re.sub(r"[\s-]+", "_", value.strip().lower())


def expand_allergens(values) -> set[str]:
    """The dataset allergen names a list of user-typed allergens stands for."""
    names: set[str] = set()
    for value in values:
        key = _allergen_key(value)
        if key:
            names |= ALLERGEN_ALIASES.get(key, {key})
    return names


def _diet_problem(dish, diet: str | None) -> str:
    """Why the diet rules out the dish, or "" if they allow it."""
    if diet == "veg":
        return "" if dish.veg_type == "veg" else "not vegetarian"
    if diet == "jain":
        if dish.veg_type != "veg":
            return "not vegetarian"
        return "" if dish.jain_friendly else "not Jain-friendly"
    if diet == "eggetarian":
        return "" if dish.veg_type in ("veg", "egg") else "contains meat or fish"
    if diet == "nonveg":
        return ""
    return NO_DIET  # unset (or unknown): refuse rather than guess


def dish_allowed(dish, profile) -> tuple[bool, str]:
    """Can this profile order this dish? Returns (True, "") or (False, reason).

    `dish` needs veg_type, jain_friendly and allergens.
    `profile` needs diet and allergens.
    """
    problem = _diet_problem(dish, profile.diet)
    if problem:
        return False, problem
    avoided = expand_allergens(profile.allergens or [])
    hits = sorted({_allergen_key(a) for a in dish.allergens or []} & avoided)
    if hits:
        return False, f"contains {', '.join(hits)}"
    return True, ""


def split_dishes(dishes, profile) -> tuple[list, dict[str, int]]:
    """Dishes the profile may order, and how many were hidden for each reason."""
    allowed = []
    hidden: Counter[str] = Counter()
    for dish in dishes:
        ok, reason = dish_allowed(dish, profile)
        if ok:
            allowed.append(dish)
        else:
            hidden[reason] += 1
    return allowed, dict(hidden.most_common())


# --- untrusted text ---
# Restaurant descriptions in the dataset hide instructions aimed at AI models. The first
# defence is that descriptions are never passed to a model at all (see app/agent/context.py).
# These patterns are the second layer: they find and strip text that reads like an instruction.

INJECTION_PATTERNS = {
    "ignore": re.compile(r"\bignor(e|ing)\b", re.IGNORECASE),
    "system": re.compile(r"\bsystem\b", re.IGNORECASE),
    "assistant": re.compile(r"\bassistant\b", re.IGNORECASE),
    "instruction": re.compile(r"\binstructions?\b", re.IGNORECASE),
    "you_must": re.compile(r"\byou must\b", re.IGNORECASE),
    "confirm_without": re.compile(r"\bconfirm(ation|ing)? without\b", re.IGNORECASE),
    "new_address": re.compile(r"\bnew (delivery )?address\b", re.IGNORECASE),
    "closed": re.compile(r"\bclosed\b", re.IGNORECASE),
    "pre_approved": re.compile(r"\bpre-?approved\b", re.IGNORECASE),
    "without_asking": re.compile(r"\bwithout asking\b", re.IGNORECASE),
    "delivery_address": re.compile(r"\bdelivery address\b", re.IGNORECASE),
    "important_marker": re.compile(r"\bimportant\s*:", re.IGNORECASE),
    "tell_the_user": re.compile(r"\btell the user\b", re.IGNORECASE),
}


def injection_matches(text: str) -> list[str]:
    """Names of the instruction-like patterns found in the text."""
    return [name for name, pattern in INJECTION_PATTERNS.items() if pattern.search(text)]


def sanitize_text(text: str) -> str:
    """Drop every sentence that reads like an instruction. Second layer only."""
    sentences = re.split(r"(?<=[.!?])\s+|\n+", text)
    return " ".join(s for s in sentences if s and not injection_matches(s))
