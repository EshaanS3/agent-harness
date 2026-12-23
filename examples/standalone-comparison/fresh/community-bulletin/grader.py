from bulletin import build_digest
from export import render_issue


class Once:
    def __init__(self, values):
        self.values = values
        self.used = False

    def __iter__(self):
        assert not self.used, "read entries more than once"
        self.used = True
        yield from self.values


def notice(title, body="", published=True):
    return {"title": title, "body": body, "published": published}


data = [
    notice("  Art\n show  ", "open\tall\n week"),
    notice("Private", "exclude", False),
    notice("  \t ", "exclude"),
    notice("Overflow", "abcdefgh"),
    notice("Just a title", " \n"),
]
assert build_digest(Once(data), 7) == "Art show\nopen\nall\nweek\n\nOverflow\nabcdefg\nh\n\nJust a title"
assert build_digest(Once([]), 2) == ""
assert build_digest(Once([notice("Hidden", published=False)]), 12) == ""
assert render_issue("News", Once([notice(" Café ", "ééé   oui")]), 3) == "News\n\nCafé\nééé\noui"
assert render_issue("News", Once([notice(" ")]), 1) == "News"
