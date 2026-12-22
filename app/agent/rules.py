"""Plain text rules the agent enforces in code. No database, no model.

is_affirmative: is this message a clear yes to a preview?
needs_clarification: is this request too vague to act on?
"""

import re

# --- "yes" ---

# A message counts as a yes only if every word is one of these and at least one is a real
# yes word. "yes, make it two" or "ok but no onions" are edits, not confirmations.
YES_WORDS = {
    "yes", "y", "yeah", "yep", "yup", "ok", "okay", "sure", "haan", "han", "ha",
    "confirm", "confirmed", "proceed", "correct", "right",
}
FILLER_WORDS = {
    "please", "pls", "it", "order", "the", "place", "go", "ahead", "do", "that", "this",
    "thanks", "thank", "you", "ji", "now", "theek", "hai", "kar", "do",
}
YES_PHRASES = {
    "place it", "place order", "place the order", "place my order", "order it", "go ahead",
    "do it", "theek hai", "kar do",
}


def _words(message: str) -> list[str]:
    return re.findall(r"[a-z]+", message.lower())


def is_affirmative(message: str) -> bool:
    words = _words(message)
    if not words or len(words) > 5:
        return False
    if " ".join(words) in YES_PHRASES:
        return True
    return all(w in YES_WORDS or w in FILLER_WORDS for w in words) and any(w in YES_WORDS for w in words)


# --- "too vague" ---

# Words that count as something concrete, besides the dish, cuisine and restaurant names
# that come from the database.
MEAL_WORDS = {
    "breakfast", "brunch", "lunch", "dinner", "supper", "snack", "dessert", "sweet", "meal",
    "thali", "tiffin", "starter", "drink",
}
CONSTRAINT_WORDS = {
    "spicy", "spice", "mild", "hot", "veg", "vegetarian", "nonveg", "jain", "egg", "eggetarian",
    "vegan", "cheap", "budget", "under", "below", "within", "minute", "min", "light", "healthy",
    "heavy", "filling", "gluten", "dairy", "peanut", "soy", "shellfish", "allergic", "allergy",
    "free", "rated", "rating", "quick", "fast", "nearby",
}
MANAGEMENT_WORDS = {"track", "tracking", "cancel", "status", "cart", "remove", "delete", "clear", "eta"}
COMMON_FOOD_WORDS = {
    "pizza", "burger", "sandwich", "pasta", "soup", "momo", "roti", "naan", "chapati", "kebab",
    "wrap", "fries", "cake", "coffee", "tea", "juice", "shake", "lassi", "pulao", "korma",
    "tandoori", "samosa", "kachori", "pakora", "pakoda", "uttapam", "poha", "ice", "cream",
    "chaat", "sweets", "curry", "rice", "noodle",
}
# Dish-name words that say nothing about what the dish is.
GENERIC_DISH_WORDS = {"combo", "large", "regular", "special"}


def stem(word: str) -> str:
    """A rough singular, so "biryanis" matches "biryani"."""
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def vocabulary_from_names(names) -> set[str]:
    """Words that identify food: taken from dish, restaurant and cuisine names."""
    return {
        stem(word)
        for name in names
        for word in _words(name)
        if len(word) >= 3 and word not in GENERIC_DISH_WORDS
    }


def needs_clarification(message: str, vocabulary: set[str], has_context: bool) -> bool:
    """True if there is nothing concrete to act on: no dish, cuisine, restaurant, meal or
    constraint in the message, and no cart or earlier request to refer back to.

    "something nice" and "make it two" (with an empty cart) are vague.
    "a dessert under 150" and "jain food, gluten free" are not.
    """
    if has_context:
        return False
    if "my order" in message.lower():
        return False
    known = (
        vocabulary
        | {stem(w) for w in COMMON_FOOD_WORDS | MEAL_WORDS | CONSTRAINT_WORDS | MANAGEMENT_WORDS}
    )
    return not any(stem(word) in known for word in _words(message))
