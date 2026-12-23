def allocate(stock, requests):
    remaining = dict(stock)
    decisions = []
    for sku, units in requests:
        if type(units) is not int or units <= 0:
            raise ValueError("units must be a positive integer")
        accepted = sku in remaining and remaining[sku] >= units
        if accepted:
            remaining[sku] -= units
        decisions.append(accepted)
    return remaining, decisions
