"""The thinnest chunker, shared by the raw GLiNER runs."""


def whitespace_chunks(text, limit=1000):
    """The thinnest chunker: consecutive pieces of at most `limit` characters, cut at a space."""
    out, start = [], 0
    while start < len(text):
        end = min(start + limit, len(text))
        if end < len(text):
            cut = text.rfind(" ", start + 1, end)
            end = cut if cut > start else end
        out.append((start, end))
        start = end + 1 if end < len(text) and text[end] == " " else end
    return out
