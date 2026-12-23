from storage import read_log


def open_jobs(events):
    return [event["id"] for event in read_log(events) if event["status"] == "open"]
