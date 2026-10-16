"""Local BM25 and reciprocal-rank fusion over active paper chunks."""

import math
import re
from collections import Counter

STOPWORDS = {"a", "an", "and", "are", "as", "at", "be", "by", "can", "did", "do",
             "does", "for", "from", "had", "has", "have", "how", "in", "into", "is",
             "it", "of", "on", "or", "paper", "study", "that", "the", "their", "these",
             "this", "those", "to", "was", "were", "what", "when", "where", "which",
             "who", "why", "with"}


def terms(text: str) -> list[str]:
    words = []
    for word in re.findall(r"\w+", text.casefold()):
        if len(word) < 3 or word in STOPWORDS:
            continue
        if word.endswith("ies") and len(word) > 5:
            word = word[:-3] + "y"
        elif word.endswith("s") and not word.endswith("ss") and len(word) > 4:
            word = word[:-1]
        words.append(word)
    return words


def rank_chunks(chunks: list, query: str, limit: int = 20) -> list:
    query_terms = list(dict.fromkeys(terms(query)))[:20]
    if not query_terms or not chunks:
        return []
    frequencies = [Counter(terms(chunk.text)) for chunk in chunks]
    lengths = [sum(freq.values()) for freq in frequencies]
    average = max(1, sum(lengths) / len(lengths))
    document_frequency = Counter(term for freq in frequencies for term in query_terms if freq[term])
    scored = []
    for chunk, freq, length in zip(chunks, frequencies, lengths, strict=True):
        score = 0.0
        for term in query_terms:
            tf = freq[term]
            if not tf:
                continue
            idf = math.log1p((len(chunks) - document_frequency[term] + .5) /
                             (document_frequency[term] + .5))
            score += idf * (tf * 2.2) / (tf + 1.2 * (.25 + .75 * length / average))
        if score > 0:
            scored.append((score, chunk))
    scored.sort(key=lambda pair: (-pair[0], pair[1].physical_page, pair[1].start_offset))
    return [chunk for _, chunk in scored[:limit]]


def rank_hybrid(chunks: list, query: str, vectors: dict,
                query_vector: list[float], limit: int = 20) -> list:
    """Fuse complete keyword and dense rankings without comparing raw scores."""
    keyword = rank_chunks(chunks, query, limit=len(chunks))
    dense = sorted((chunk for chunk in chunks if chunk.id in vectors),
                   key=lambda chunk: (-sum(a * b for a, b in zip(
                       vectors[chunk.id], query_vector, strict=True)),
                       chunk.physical_page, chunk.start_offset))
    combined = {}
    for candidates in (keyword, dense):
        for position, chunk in enumerate(candidates, 1):
            combined[chunk.id] = combined.get(chunk.id, 0) + 1 / (60 + position)
    return sorted((chunk for chunk in chunks if chunk.id in combined),
                  key=lambda chunk: (-combined[chunk.id], chunk.physical_page,
                                     chunk.start_offset))[:limit]
