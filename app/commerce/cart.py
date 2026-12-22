"""Carts. A user has at most one open cart, holding one restaurant's dishes."""

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.commerce import CommerceError, NotFoundError, eta
from app.guardrails import dish_allowed
from app.models import Cart, CartItem, CartStatus, Dish, Profile, Restaurant, User
from app.schemas import CartLine, CartRestaurant, CartView

MAX_QUANTITY = 20  # per dish


def get_open_cart(session: Session, user_id: int) -> Cart | None:
    return session.scalar(
        select(Cart).where(Cart.user_id == user_id, Cart.status == CartStatus.OPEN)
    )


def cart_lines(session: Session, cart_id: int) -> list[CartLine]:
    """The cart's items at current menu prices, in a stable order."""
    rows = session.execute(
        select(CartItem, Dish)
        .join(Dish, Dish.id == CartItem.dish_id)
        .where(CartItem.cart_id == cart_id)
        .order_by(CartItem.dish_id)
    )
    return [
        CartLine(
            dish_id=dish.id,
            name=dish.name,
            quantity=item.quantity,
            unit_price=dish.price,
            line_total=dish.price * item.quantity,
        )
        for item, dish in rows
    ]


def cart_eta_minutes(session: Session, user_id: int, cart: Cart) -> int | None:
    """None if the cart is empty or we do not know where the user is."""
    slowest_prep = session.scalar(
        select(func.max(Dish.prep_minutes))
        .join(CartItem, CartItem.dish_id == Dish.id)
        .where(CartItem.cart_id == cart.id)
    )
    location = eta.user_location(session, session.get(Profile, user_id))
    if slowest_prep is None or location is None:
        return None
    return eta.eta_minutes(slowest_prep, session.get(Restaurant, cart.restaurant_id), location)


def view_cart(session: Session, user: User) -> CartView:
    cart = get_open_cart(session, user.id)
    if cart is None:
        return CartView(restaurant=None, items=[], subtotal=0, eta_minutes=None)
    restaurant = session.get(Restaurant, cart.restaurant_id)
    lines = cart_lines(session, cart.id)
    return CartView(
        restaurant=CartRestaurant.model_validate(restaurant, from_attributes=True),
        items=lines,
        subtotal=sum(line.line_total for line in lines),
        eta_minutes=cart_eta_minutes(session, user.id, cart),
    )


def check_cart_allowed(session: Session, user: User, cart: Cart) -> None:
    """Re-check every dish in the cart against the profile as it is now."""
    profile = session.get(Profile, user.id)
    dishes = session.scalars(
        select(Dish).join(CartItem, CartItem.dish_id == Dish.id).where(CartItem.cart_id == cart.id)
    )
    for dish in dishes:
        allowed, reason = dish_allowed(dish, profile)
        if not allowed:
            raise CommerceError(
                f"{dish.name} ({dish.id}) is in your cart but is not allowed for your profile: "
                f"{reason}. Remove it (add_to_cart with quantity 0) and try again."
            )


def _lock_open_cart(session: Session, cart_id: int) -> None:
    """A no-op UPDATE takes SQLite's write lock until we commit, and proves the cart is
    still open: it was not ordered or emptied since we read it."""
    still_open = session.execute(
        update(Cart)
        .where(Cart.id == cart_id, Cart.status == CartStatus.OPEN)
        .values(status=CartStatus.OPEN)
    )
    if still_open.rowcount != 1:
        raise CommerceError("Your cart was just ordered or emptied. Try again.")


def remove_from_cart(session: Session, user: User, restaurant_id: str, dish_id: str) -> CartView:
    """Remove a dish. Removing the last one clears the cart, so another restaurant can be chosen.

    Always allowed, even if the restaurant has closed: otherwise the cart would be stuck.
    """
    cart = get_open_cart(session, user.id)
    if cart is None or cart.restaurant_id != restaurant_id:
        raise CommerceError("That dish is not in your cart")
    _lock_open_cart(session, cart.id)
    item = session.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish_id)
    )
    if item is None:
        raise CommerceError("That dish is not in your cart")
    session.delete(item)
    session.flush()
    left = session.scalar(
        select(func.count()).select_from(CartItem).where(CartItem.cart_id == cart.id)
    )
    if left == 0:
        cart.status = CartStatus.CLEARED  # there are no empty open carts
    session.commit()
    return view_cart(session, user)


def add_to_cart(
    session: Session, user: User, restaurant_id: str, dish_id: str, quantity: int
) -> CartView:
    """Add `quantity` (1 to 20) of a dish. Quantity 0 removes the dish instead."""
    if not 0 <= quantity <= MAX_QUANTITY:
        raise CommerceError(f"Quantity must be between 0 and {MAX_QUANTITY} (0 removes the dish)")
    if quantity == 0:
        return remove_from_cart(session, user, restaurant_id, dish_id)

    restaurant = session.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise NotFoundError(f"No restaurant with id {restaurant_id}")
    if not restaurant.is_open:
        raise CommerceError(f"{restaurant.name} is closed and is not taking orders")
    dish = session.get(Dish, dish_id)
    if dish is None or dish.restaurant_id != restaurant_id:
        raise NotFoundError(f"Dish {dish_id} is not on the menu of restaurant {restaurant_id}")
    allowed, reason = dish_allowed(dish, session.get(Profile, user.id))
    if not allowed:
        raise CommerceError(f"{dish.name} ({dish.id}) is not allowed for your profile: {reason}")
    # The Rs 2000 budget rule is applied at preview and place time (confirmations.py), not here.

    cart = get_open_cart(session, user.id)
    if cart is None:
        cart = Cart(user_id=user.id, restaurant_id=restaurant_id)
        session.add(cart)
        try:
            session.flush()
        except IntegrityError:  # another request opened a cart at the same moment
            session.rollback()
            raise CommerceError("Your cart changed while adding. Try again.")
    else:
        if cart.restaurant_id != restaurant_id:
            other = session.get(Restaurant, cart.restaurant_id)
            raise CommerceError(
                f"Your cart already has items from {other.name} ({other.id}). "
                "A cart holds one restaurant only. Remove those items "
                "(add_to_cart with quantity 0) to switch."
            )
        _lock_open_cart(session, cart.id)

    item = session.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish_id)
    )
    if item is None:
        session.add(CartItem(cart_id=cart.id, dish_id=dish_id, quantity=quantity))
    elif item.quantity + quantity > MAX_QUANTITY:
        raise CommerceError(f"You can have at most {MAX_QUANTITY} of one dish")
    else:
        item.quantity += quantity
    session.commit()
    return view_cart(session, user)
