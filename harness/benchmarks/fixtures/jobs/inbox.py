import json


def decode(lines):
    return [json.loads(line) for line in lines if line.strip()], []
