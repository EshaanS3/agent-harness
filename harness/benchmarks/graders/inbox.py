from inbox import decode

lines = [
    "   ", "{", '{"id":"  a ", "minutes": 0, "extra":true}', "null", "[]",
    '{"id": 7, "minutes": 42}', '{"id": " ", "minutes": 0}', "",
    '{"id":"x","minutes":true}', '{"id":"x","minutes":1.0}',
    '{"id":"x","minutes":-1}', '{"id":"x","minutes":"5"}',
    '{"id":"a","minutes":24}', '{"id":"雪","minutes":1}', '{"id":"x"}',
]
assert decode([]) == ([], [])
assert decode(iter(lines)) == (
    [{"id": "a", "minutes": 0}, {"id": "a", "minutes": 24}, {"id": "雪", "minutes": 1}],
    [2, 4, 5, 6, 7, 9, 10, 11, 12, 15],
)
assert decode(["{}", "false", '"string"', "42"]) == ([], [1, 2, 3, 4])
