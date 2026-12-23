from bulletin import build_digest


def render_issue(issue_name, entries, width):
    digest = build_digest(entries, width)
    return issue_name + "\n\n" + digest if digest else issue_name
