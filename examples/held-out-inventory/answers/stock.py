import re


def parse_stock(lines):
    stock = {}
    for number, line in enumerate(lines, 1):
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        fields = [part.strip() for part in text.split(",")]
        if len(fields) != 2:
            raise ValueError(f"line {number}: expected SKU,count")
        sku, count = fields
        if not re.fullmatch(r"[a-zA-Z0-9-]+", sku) or not re.fullmatch(r"[0-9]+", count):
            raise ValueError(f"line {number}: invalid SKU or count")
        sku = sku.upper()
        stock[sku] = stock.get(sku, 0) + int(count)
    return stock
