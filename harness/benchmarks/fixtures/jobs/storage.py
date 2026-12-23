"""Storage boundary. Revisions increase independently per ID."""


def read_log(events):
    for job_id, revision, payload in events:
        yield {"key": job_id, "rev": revision, "data": payload}
