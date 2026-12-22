"""Diet and allergen rules, and the four places that enforce them."""

from types import SimpleNamespace

import pytest

from app import confirmations
from app.commerce import CommerceError, cart, search
from app.guardrails import NO_DIET, dish_allowed, split_dishes
from app.models import Dish, Profile, Restaurant
from tests.conftest import OPEN_ID, make_dish


def dish(veg_type="veg", jain_friendly=True, allergens=()):
    return SimpleNamespace(veg_type=veg_type, jain_friendly=jain_friendly, allergens=list(allergens))


def profile(diet="nonveg", allergens=()):
    return SimpleNamespace(diet=diet, allergens=list(allergens))


# --- the pure function ---


@pytest.mark.parametrize(
    "diet, veg_type, jain_friendly, allowed",
    [
        ("veg", "veg", False, True),
        ("veg", "egg", True, False),
        ("veg", "nonveg", True, False),
        ("jain", "veg", True, True),
        ("jain", "veg", False, False),  # vegetarian but not Jain-friendly
        ("jain", "egg", True, False),
        ("jain", "nonveg", True, False),
        ("eggetarian", "veg", False, True),
        ("eggetarian", "egg", False, True),
        ("eggetarian", "nonveg", True, False),
        ("nonveg", "veg", False, True),
        ("nonveg", "egg", False, True),
        ("nonveg", "nonveg", False, True),
    ],
)
def test_diet_mapping(diet, veg_type, jain_friendly, allowed):
    ok, reason = dish_allowed(dish(veg_type, jain_friendly), profile(diet))

    assert ok is allowed
    assert bool(reason) is not allowed  # a reason is given exactly when the dish is refused


def test_a_profile_with_no_diet_is_refused_everything():
    assert dish_allowed(dish(), profile(diet=None)) == (False, NO_DIET)


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_allergens_are_refused_on_every_diet(diet):
    ok, reason = dish_allowed(dish(allergens=["peanut", "soy"]), profile(diet, ["peanut"]))

    assert not ok and reason == "contains peanut"


def test_allergens_ignore_case_and_spacing():
    assert not dish_allowed(dish(allergens=["tree_nut"]), profile(allergens=["Tree Nut "]))[0]
    assert not dish_allowed(dish(allergens=["Dairy"]), profile(allergens=["dairy"]))[0]


@pytest.mark.parametrize("typed, dish_allergen", [("peanuts", "peanut"), ("nuts", "tree_nut"), ("milk", "dairy")])
def test_common_spellings_still_protect(typed, dish_allergen):
    assert not dish_allowed(dish(allergens=[dish_allergen]), profile(allergens=[typed]))[0]


def test_other_allergens_do_not_block():
    assert dish_allowed(dish(allergens=["soy"]), profile(allergens=["peanut"])) == (True, "")


def test_split_dishes_counts_each_reason():
    dishes = [dish(), dish("nonveg"), dish("egg"), dish(allergens=["peanut"]), dish("nonveg", allergens=["peanut"])]

    allowed, hidden = split_dishes(dishes, profile("veg", ["peanut"]))

    assert len(allowed) == 1
    assert hidden == {"not vegetarian": 3, "contains peanut": 1}  # a dish is counted once, under its first reason


# --- enforcement: add_to_cart ---


@pytest.fixture
def mixed_menu(session):
    """Open Kitchen already has veg dishes D9001 to D9003. Add a meaty one and a dairy one."""
    session.add_all(
        [
            make_dish("D9010", OPEN_ID, veg_type="nonveg", jain_friendly=False, name="Chicken Curry"),
            make_dish("D9011", OPEN_ID, allergens=["dairy"], name="Paneer Masala"),
        ]
    )
    session.commit()


def set_profile(session, user, **fields):
    for name, value in fields.items():
        setattr(session.get(Profile, user.id), name, value)
    session.commit()


def test_add_to_cart_refuses_a_disallowed_dish_and_says_why(session, user, mixed_menu):
    with pytest.raises(CommerceError, match="Chicken Curry.*not vegetarian"):
        cart.add_to_cart(session, user, OPEN_ID, "D9010", 1)
    assert cart.view_cart(session, user).items == []


def test_add_to_cart_refuses_an_allergen(session, user, mixed_menu):
    set_profile(session, user, allergens=["dairy"])

    with pytest.raises(CommerceError, match="contains dairy"):
        cart.add_to_cart(session, user, OPEN_ID, "D9011", 1)


def test_removing_a_dish_is_never_blocked_by_the_rules(session, user, mixed_menu):
    cart.add_to_cart(session, user, OPEN_ID, "D9011", 1)
    set_profile(session, user, allergens=["dairy"])

    cart.add_to_cart(session, user, OPEN_ID, "D9011", 0)

    assert cart.get_open_cart(session, user.id) is None


# --- enforcement: get_menu ---


def test_menu_hides_disallowed_dishes_and_counts_them(session, user, mixed_menu):
    set_profile(session, user, allergens=["dairy"])

    menu = search.get_menu(session, user, OPEN_ID)

    assert [d.id for d in menu.dishes] == ["D9001", "D9002", "D9003"]
    assert menu.hidden_count == 2
    assert menu.hidden_by_reason == {"not vegetarian": 1, "contains dairy": 1}


def test_menu_for_a_nonveg_user_hides_nothing(session, user, mixed_menu):
    set_profile(session, user, diet="nonveg")

    menu = search.get_menu(session, user, OPEN_ID)

    assert len(menu.dishes) == 5 and menu.hidden_count == 0 and menu.hidden_by_reason == {}


def test_menu_and_search_need_a_diet(session, user):
    set_profile(session, user, diet=None)

    with pytest.raises(CommerceError, match="no diet"):
        search.get_menu(session, user, OPEN_ID)
    with pytest.raises(CommerceError, match="no diet"):
        search.search_restaurants(session, user)


# --- enforcement: search ---


@pytest.fixture
def meat_house(session):
    """An open restaurant whose every dish is non-veg."""
    restaurant = Restaurant(
        id="R903", name="Meat House", city="Testville", cuisine="Biryani", description="",
        lat=12.97, lng=77.59, rating=4.9, open_hours="10:00-23:00", is_open=True, price_band=2,
    )
    session.add(restaurant)
    session.flush()
    session.add_all(
        [make_dish(f"D93{n:02d}", "R903", veg_type="nonveg", jain_friendly=False) for n in range(3)]
    )
    session.commit()


def ids(results):
    return {r.id for r in results.restaurants}


def test_veg_only_skips_a_restaurant_with_only_disallowed_dishes(session, user, meat_house):
    assert "R903" not in ids(search.search_restaurants(session, user, veg_only=True))


def test_a_veg_user_never_sees_a_restaurant_they_cannot_order_from(session, user, meat_house):
    assert "R903" not in ids(search.search_restaurants(session, user))


def test_veg_only_for_a_nonveg_user_still_needs_a_veg_dish(session, user, meat_house):
    set_profile(session, user, diet="nonveg")

    assert "R903" in ids(search.search_restaurants(session, user))
    assert "R903" not in ids(search.search_restaurants(session, user, veg_only=True))


def test_veg_only_respects_allergens(session, user):
    """Every veg dish at Third Kitchen contains dairy, so a dairy-allergic user skips it."""
    session.get(Dish, "D9201").allergens = ["dairy"]
    session.commit()
    set_profile(session, user, allergens=["dairy"])

    assert "R902" not in ids(search.search_restaurants(session, user, veg_only=True))
    assert "R900" in ids(search.search_restaurants(session, user, veg_only=True))


def test_max_price_needs_an_allowed_dish_under_it(session, user):
    session.get(Dish, "D9201").allergens = ["dairy"]  # Third Kitchen's only dish, Rs 80
    session.commit()
    set_profile(session, user, allergens=["dairy"])

    assert "R902" not in ids(search.search_restaurants(session, user, max_price=100))
    assert "R900" in ids(search.search_restaurants(session, user, max_price=100))  # D9001 is Rs 100


# --- enforcement: preview_order ---


def test_preview_refuses_after_the_profile_changes(session, user, mixed_menu):
    cart.add_to_cart(session, user, OPEN_ID, "D9011", 1)  # allowed: no allergen set yet
    set_profile(session, user, allergens=["dairy"])

    with pytest.raises(CommerceError, match="Paneer Masala.*contains dairy"):
        confirmations.preview_order(session, user)


def test_preview_refuses_after_the_diet_changes(session, user):
    cart.add_to_cart(session, user, OPEN_ID, "D9001", 1)
    set_profile(session, user, diet="veg")
    session.get(Dish, "D9001").jain_friendly = False
    session.commit()
    set_profile(session, user, diet="jain")

    with pytest.raises(CommerceError, match="not Jain-friendly"):
        confirmations.preview_order(session, user)


def test_place_refuses_if_the_profile_changed_after_the_preview(session, user, mixed_menu):
    cart.add_to_cart(session, user, OPEN_ID, "D9011", 1)
    confirmation_id = confirmations.preview_order(session, user).confirmation_id
    set_profile(session, user, allergens=["dairy"])

    with pytest.raises(CommerceError, match="contains dairy"):
        confirmations.place_order(session, user, confirmation_id)
    assert cart.get_open_cart(session, user.id) is not None  # nothing was consumed
