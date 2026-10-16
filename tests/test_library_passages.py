from app.ingestion import run_once
from tests.conftest import library, mutate, register, upload


async def test_library_passage_search_uses_only_ready_active_owned_papers(client, text_pdf):
    http, app = client
    await register(http, "library-search@example.org")
    first_library = await library(http, "First")
    second_library = await library(http, "Second")
    first = await upload(http, first_library, text_pdf, key="first", filename="alpha.pdf")
    second = await upload(http, first_library, text_pdf + b"\n%second", key="second", filename="beta.pdf")
    first_id = first.json()["paper_id"]
    second_id = second.json()["paper_id"]

    path = f"/api/v1/libraries/{first_library}/passages"
    assert (await http.get(path, params={"query": "evidence recall"})).json()["items"] == []
    assert await run_once(app)
    results = (await http.get(path, params={"query": "evidence recall"})).json()
    assert results["mode"] == "keyword_only"
    assert results["items"] and all(item["paper_id"] == first_id for item in results["items"])
    first_item = results["items"][0]
    assert first_item["paper_title"] == "alpha"
    page = (await http.get(f"/api/v1/papers/{first_id}/pages/{first_item['physical_page']}")).json()
    assert page["text"][first_item["start_offset"]:first_item["end_offset"]] == first_item["excerpt"]

    assert await run_once(app)
    combined = (await http.get(path, params={"query": "evidence recall"})).json()["items"]
    assert {item["paper_id"] for item in combined} == {first_id, second_id}
    assert {item["paper_title"] for item in combined} == {"alpha", "beta"}
    assert (await http.get(f"/api/v1/libraries/{second_library}/passages",
                           params={"query": "evidence recall"})).json()["items"] == []
    assert (await http.get(path, params={"query": "evidence recall", "limit": 1})).json()["items"] == combined[:1]
    assert (await http.get(path, params={"query": "what does this paper"})).status_code == 422
    assert (await http.get(path, params={"query": "evidence", "limit": 21})).status_code == 422

    await mutate(http, "DELETE", f"/papers/{first_id}")
    remaining = (await http.get(path, params={"query": "evidence recall"})).json()["items"]
    assert remaining and all(item["paper_id"] == second_id for item in remaining)
    await mutate(http, "POST", "/auth/session/logout")
    await register(http, "other-reader@example.org")
    assert (await http.get(path, params={"query": "evidence recall"})).status_code == 404
