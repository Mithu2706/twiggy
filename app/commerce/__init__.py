"""Commerce rules: search, cart, orders, ETA."""


class CommerceError(Exception):
    """A business rule said no. The message is safe to show to the caller."""

    status_code = 400


class NotFoundError(CommerceError):
    status_code = 404
