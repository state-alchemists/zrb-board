"""Errors raised by the semantic patch engine."""


class PatchError(ValueError):
    """A patch operation that could not be applied cleanly."""
