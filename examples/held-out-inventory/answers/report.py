from allocation import allocate
from stock import parse_stock


def build_report(lines, requests):
    stock = parse_stock(lines)
    requested = list(requests)
    remaining, accepted = allocate(stock, iter(requested))
    return {
        "remaining": sorted(remaining.items()),
        "accepted_units": sum(units for (_, units), ok in zip(requested, accepted) if ok),
        "rejected_requests": accepted.count(False),
    }
