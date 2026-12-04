"""Brute Force's case-insensitive name hash."""


def _make_table():
    table = []
    for value in range(256):
        state = value
        for _ in range(8):
            shifted = (state >> 1) | (state & 0x80000000)
            state = shifted ^ 0xEDB88320 if state & 1 else shifted
        table.append(state)
    return tuple(table)


TABLE = _make_table()


def name_hash(name):
    if isinstance(name, str):
        name = name.encode("latin-1")
    state = 0xFFFFFFFF
    for byte in bytes(name).lower():
        state = TABLE[(byte ^ state) & 0xFF] ^ (state >> 8)
    return state ^ 0xFFFFFFFF


def label(value, names=None):
    if names and value in names:
        return names[value]
    return f"#{value:08x}"
