from formatting import tidy, wrap_lines


def build_digest(entries, width):
    blocks = []
    for entry in entries:
        if not entry["published"]:
            continue
        title = tidy(entry["title"])
        if title:
            blocks.append("\n".join([title, *wrap_lines(entry["body"], width)]))
    return "\n\n".join(blocks)
