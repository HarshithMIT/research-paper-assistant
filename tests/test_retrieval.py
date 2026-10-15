from types import SimpleNamespace

from app.retrieval import rank_chunks, terms


def chunk(text, page):
    return SimpleNamespace(text=text, physical_page=page, start_offset=0)


def test_bm25_handles_natural_questions_and_plural_variants():
    corpus = [chunk("Retrieval improved evidence recall in the experiment.", 1),
              chunk("Small samples limit broad conclusions.", 2),
              chunk("Unrelated background and bibliography.", 3)]
    result = rank_chunks(corpus, "What limits the conclusions of this study?")
    assert result[0].physical_page == 2
    assert all(item.physical_page != 3 for item in result)
    assert terms("What does this paper say?") == ["say"]
    assert rank_chunks(corpus, "What does this paper say?") == []
