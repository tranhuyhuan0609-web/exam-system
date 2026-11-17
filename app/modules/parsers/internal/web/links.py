"""Links of a source's listing page: which pages to fetch next, and where each sits in the source's table of contents.

Ported from the V1 Scrapy spider (`app/pipeline/crawl/spider.py`, `_follow` and `_extracted`) onto lxml, as a pure
function: the crawler (A02) fetches the page through its guards and hands the HTML here, then enqueues what comes
back. Walking the headings and links of the page in order, a chapter heading (or the page's own h1) sets the chapter
of the links below it, and a link's text names its lesson. Only URLs matching a `follow` rule of the site config on
the site's own host are returned; ids found in the raw HTML (`extract` rules, e.g. ``checkOption(89475,``) become
detail URLs.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

from lxml import html as lxml_html

from app.modules.parsers.internal.web.models import SiteConfig

_HEADINGS_AND_LINKS = ".//*[self::h1 or self::h2 or self::h3 or self::h4 or self::a]"


@dataclass(frozen=True, slots=True)
class DiscoveredLink:
    url: str
    kind: str  # listing | detail | file
    chapter: str = ""
    lesson: str = ""


def _text(node) -> str:
    return " ".join(" ".join(node.itertext()).split())


def discover_links(
    site: SiteConfig, html: str, page_url: str, context: Mapping[str, str] | None = None
) -> list[DiscoveredLink]:
    """The pages a listing page leads to, in page order, each once (see the module docstring).

    `context` is the one the listing was reached with: ``chapter`` (current chapter), ``prefix`` (a seed's
    ``scope_prefix``: links outside it belong to another book) and ``seed_chapter``.
    """
    ctx = dict(context or {})
    host = urlparse(site.base_url).hostname
    toc = site.toc
    doc = lxml_html.fromstring(html)
    found: dict[str, DiscoveredLink] = {}

    h1 = " ".join(" ".join(t for el in doc.xpath("//h1") for t in el.itertext()).split())
    chapter = toc.chapter_of(h1) or ctx.get("chapter", "")
    area = next((hit[0] for xp in toc.scope if (hit := doc.xpath(xp))), None)
    if area is None:
        bodies = doc.xpath("//body")
        area = bodies[0] if bodies else doc
    for node in area.xpath(_HEADINGS_AND_LINKS):
        text = _text(node)
        if node.tag != "a":
            chapter = toc.chapter_of(text) or chapter
            continue
        href = node.get("href")
        if not href:
            continue
        url = urljoin(page_url, href).split("#")[0]
        rule = site.rule_for(url)
        if rule is not None and rule.strip_query:
            url = url.split("?")[0]
        if rule is None or urlparse(url).hostname != host:
            continue
        if ctx.get("prefix") and not url.startswith(ctx["prefix"]):
            continue  # another book linked from this one
        link_chapter = toc.chapter_of(text)
        child_chapter = link_chapter or chapter or ""
        lesson = "" if link_chapter else (toc.lesson_of(text) or "")
        if rule.kind == "listing":  # a listing names its own chapters (a seed's fixed chapter carries on)
            child_chapter, lesson = link_chapter or ctx.get("seed_chapter", ""), ""
        if site.auto_toc and rule.kind == "detail" and not child_chapter:
            continue  # reached again from its chapter page, with the right context
        found.setdefault(url, DiscoveredLink(url, rule.kind, child_chapter, lesson))

    for rule in site.follow:  # detail URLs built from ids in the page (showAnswer(89475) -> /bai-tap-89475.html)
        if not (rule.extract and rule.url):
            continue
        for ident in dict.fromkeys(re.findall(rule.extract, html)):
            url = rule.url.format(id=ident)
            found.setdefault(url, DiscoveredLink(url, "detail", ctx.get("chapter", ""), ""))
    return list(found.values())
