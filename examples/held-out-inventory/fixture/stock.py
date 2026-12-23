"""Read stock counts from one SKU,count record per line."""


def parse_stock(lines):
    stock = {}
    for line in lines:
        if line.strip():
            sku, count = line.split(",")
            stock[sku] = int(count)
    return stock
