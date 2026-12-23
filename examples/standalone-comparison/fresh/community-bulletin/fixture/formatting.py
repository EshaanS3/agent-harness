import textwrap


def tidy(text):
    return " ".join(text.split())


def wrap_lines(text, width):
    return textwrap.wrap(tidy(text), width=width, break_long_words=True, break_on_hyphens=False)
