"""A site crawl on V11.3 (the V1 Scrapy / Kafka crawler, ported): seeds -> listing pages -> question pages -> DRAFTs.

Offline: the DNS answers, the web (an httpx MockTransport) and the AI (none: the pages' own keys are kept) are injected.
What is checked: a content author starts the crawl of a `loigiaihay` source from a chapter page; the worker's queue
pass reads the chapter's links through the site adapter (chapter / lesson of the source's table of contents) and
queues the two lesson pages; the next pass imports their questions as DRAFTs with the page's key and worked solution
and the source's rights; the queue then stays empty and walking the same chapter again queues nothing.
"""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
from sqlalchemy import text

from app.db import SessionLocal
from app.modules.crawler.internal.politeness import DomainPolitenessLimiter
from app.modules.crawler.public import discover_and_enqueue, process_crawl_queue_once
from app.ops.seed_demo import seed_demo
from tests.ai_fakes import fake_solver, no_ai_settings
from tests.test_question_bank_api_db import _login
from tests.test_web_site_adapters import LGH_CHAPTER, LGH_PAGE

CHAPTER = "https://loigiaihay.com/bai-tap-trac-nghiem-chu-de-1-mo-ta-chuyen-dong-e1.html"
LESSON_1 = "https://loigiaihay.com/trac-nghiem-vat-li-10-bai-1-canh-dieu-co-dap-an-a1.html"
LESSON_2 = "https://loigiaihay.com/trac-nghiem-vat-li-10-bai-2-canh-dieu-co-dap-an-a2.html"


async def _rows(sql: str, **params):
    async with SessionLocal() as session:
        return (await session.execute(text(sql), params)).mappings().all()


def _q(sql: str, **params):
    return asyncio.run(_rows(sql, **params))


class Web:
    def __init__(self) -> None:
        self.pages = {
            CHAPTER: LGH_CHAPTER,
            LESSON_1: LGH_PAGE,
            LESSON_2: LGH_PAGE.replace("900001", "910001").replace("900002", "910002"),
        }
        self.requests: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        body = self.pages.get(str(request.url))
        if body is None:
            return httpx.Response(404)
        return httpx.Response(200, text=body, headers={"content-type": "text/html; charset=utf-8"})


@pytest.fixture
def world(client):
    seeded = asyncio.run(seed_demo())
    author = _login(client, "content_author@h2edu.demo")
    made = client.post(
        "/api/v1/crawler/sources",
        headers=author,
        json={"name": "Lời giải hay", "base_uri": "https://loigiaihay.com", "allowed_domains": ["loigiaihay.com"],
              "rights_status": "LICENSED", "adapter_key": "loigiaihay"},
    )  # fmt: skip
    assert made.status_code == 201, made.text
    web = Web()
    return {
        "tenant_id": uuid.UUID(seeded["tenant"]["id"]),
        "author": author,
        "teacher": _login(client, "teacher@h2edu.demo"),
        "source_id": made.json()["id"],
        "web": web,
        "network": {
            "resolve_host": lambda host: ["104.21.0.10"] if host == "loigiaihay.com" else [],
            "transport": httpx.MockTransport(web),
            "politeness": DomainPolitenessLimiter(min_interval_sec=0),
        },
    }


def _pass(w) -> object:
    solver, _ = fake_solver({}, settings=no_ai_settings())
    return asyncio.run(process_crawl_queue_once(w["tenant_id"], solver, limit=10, **w["network"]))


def test_a_site_crawl_walks_the_table_of_contents_and_stores_the_pages_questions_as_drafts(client, world):
    adapters = client.get("/api/v1/crawler/sources/site-adapters", headers=world["author"])
    assert adapters.status_code == 200
    assert {"vietjack", "loigiaihay", "hoc247", "tuyensinh247"} <= {a["adapter_key"] for a in adapters.json()}

    started = client.post(
        f"/api/v1/crawler/sources/{world['source_id']}/site-crawl",
        headers=world["author"],
        json={"seed_urls": [CHAPTER]},
    )
    assert started.status_code == 200, started.text
    assert started.json()["queued"] == [CHAPTER]

    first = _pass(world)  # the chapter page: its two lessons are queued, the sidebar's link is not
    assert (first.listings, first.details, first.queued, first.failed) == (1, 0, 2, 0), first
    queued = _q("SELECT url FROM crawl_urls WHERE status = 'PENDING' ORDER BY url")
    assert [r["url"] for r in queued] == [LESSON_1, LESSON_2]

    # the lesson pages: their questions, with the page's key and solution; lesson 2 repeats lesson 1's questions
    # (same text, other ids on the site), which the content hash keeps once
    second = _pass(world)
    assert (second.details, second.questions_created, second.failed) == (2, 2, 0), second
    stored = _q(
        "SELECT q.publication_status, q.rights_status, a.answer_schema, a.rationale_json "
        "FROM questions q JOIN question_versions v ON v.question_id = q.id "
        "JOIN question_version_answers a ON a.question_version_id = v.id "
        "WHERE q.tenant_id = :t AND q.stable_code LIKE 'CRAWL-%' ORDER BY q.stable_code",
        t=world["tenant_id"],
    )
    assert len(stored) == 2
    assert {(r["publication_status"], r["rights_status"]) for r in stored} == {("DRAFT", "LICENSED")}
    assert {"correct_option": "B"} in [r["answer_schema"] for r in stored]
    assert any("chiều dài và gia tốc trọng trường" in (r["rationale_json"].get("solution_steps") or "") for r in stored)
    fetched = _q("SELECT count(*) AS n FROM crawl_urls WHERE status = 'FETCHED'")[0]["n"]
    assert fetched == 3 and _q("SELECT count(*) AS n FROM crawl_fetches")[0]["n"] == 3

    third = _pass(world)
    assert (third.listings, third.details) == (0, 0), "nothing left in the queue"
    again = asyncio.run(
        discover_and_enqueue(
            tenant_id=world["tenant_id"], source_id=uuid.UUID(world["source_id"]), url=CHAPTER,
            requested_by=uuid.uuid4(), **world["network"],
        )
    )  # fmt: skip
    assert (again.found, len(again.queued), again.already_known) == (2, 0, 2), "fetched lessons are not queued again"


def test_a_site_crawl_is_started_by_an_author_and_needs_a_site_adapter(client, world):
    assert (
        client.post(f"/api/v1/crawler/sources/{world['source_id']}/site-crawl", headers=world["teacher"], json={})
    ).status_code == 403
    plain = client.post(
        "/api/v1/crawler/sources",
        headers=world["author"],
        json={"name": "Không có adapter", "allowed_domains": ["de.example.edu.vn"], "rights_status": "LICENSED",
              "adapter_key": None},
    )  # fmt: skip
    refused = client.post(f"/api/v1/crawler/sources/{plain.json()['id']}/site-crawl", headers=world["author"], json={})
    assert refused.status_code == 422 and refused.json()["policy_code"] == "NO_SITE_ADAPTER"
    # a seed outside the source's allowlist is refused by the crawl gates, before anything is queued
    outside = client.post(
        f"/api/v1/crawler/sources/{world['source_id']}/site-crawl",
        headers=world["author"],
        json={"seed_urls": ["https://evil.example/trac-nghiem-x-co-dap-an-a1.html"]},
    )
    assert outside.status_code == 403, outside.text
    # the source's own seeds are the default
    seeds = client.post(f"/api/v1/crawler/sources/{world['source_id']}/site-crawl", headers=world["author"], json={})
    assert seeds.status_code == 200 and seeds.json()["queued_count"] == 31
    assert world["web"].requests == [], "starting a crawl fetches nothing: the worker does"
