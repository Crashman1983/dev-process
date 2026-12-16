def total(values):
    """The sum of the present values; `None` is skipped, zero is kept."""
    return sum(v for v in values if v is not None)
