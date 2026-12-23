"""Combine published notices into a plain-text digest."""


def build_digest(entries, width):
    return "\n".join(entry["title"] for entry in entries)
