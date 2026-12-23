from storage import read_log


def open_jobs(events):
    current = {}
    for entry in read_log(events):
        key = entry["key"]
        if key not in current or entry["rev"] >= current[key]["rev"]:
            current[key] = entry
    return sorted(key for key, entry in current.items()
                  if entry["data"] is not None and entry["data"]["status"] == "open")
