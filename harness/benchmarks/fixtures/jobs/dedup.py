def earliest(rows):
    """Collapse incoming observations to one per job."""
    return list({row["id"]: row for row in rows}.values())
