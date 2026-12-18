def allowed_count(
    previous: int,
    batch_size: int,
    limit: int,
    is_new: bool = False,
) -> int:
    remaining = max(limit - previous, 0)
    if is_new:
        remaining = max(remaining, 1)
    return min(batch_size, remaining)
