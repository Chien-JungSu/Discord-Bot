"""免費多後端容錯網路搜尋服務 (`services.web_search`)。

設計重點：
- 全免費免金鑰優先：主路徑使用 `ddgs` 多引擎元搜尋，失敗或受限時自動降級至
  純 `aiohttp` 備援鏈（Google News RSS / DuckDuckGo HTML / Wikipedia API /
  DuckDuckGo Instant Answer API），不綁定單一搜尋端點。
- 可選增強後端：若 `.env` 有設定 `SEARXNG_URL` 或 `TAVILY_API_KEY`，優先採用。
- 非同步友善：`ddgs` 透過 `asyncio.to_thread` + 逾時保護執行；`aiohttp` 全程
  使用 `cogs.tls.create_verified_ssl_context()` 驗證憑證；絕不嘗試繞過 CAPTCHA。
- 防呆與安全：內建有界 TTL 快取、並發限流 Semaphore、HTTP/HTTPS 白名單過濾與
  `cogs.sanitize.redact_secrets()` 錯誤脫敏。
"""
from __future__ import annotations

import asyncio
import html
import os
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urlparse

import aiohttp

from cogs.sanitize import redact_secrets
from cogs.tls import create_verified_ssl_context

try:
    from ddgs import DDGS
except ImportError:
    DDGS = None


# ---------- 可調常數 ----------
WEB_SEARCH_CACHE_TTL = 300.0
WEB_SEARCH_CACHE_MAX_SIZE = 128
DEFAULT_MAX_RESULTS = 5
MAX_RESULTS_LIMIT = 8
MAX_QUERY_CHARS = 300
MAX_TITLE_CHARS = 140
MAX_SNIPPET_CHARS = 260
MAX_XML_BYTES = 512 * 1024
REQUEST_TIMEOUT = 10.0

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
}
_WIKI_HEADERS = {
    "User-Agent": "JihuiDiscordBotWebSearch/1.0 (https://discord.com)",
    "Accept": "application/json",
}

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_BLOCK_HTML_TAG_RE = re.compile(
    r"</?(?:br|p|div|li|ul|ol|tr|td|th|h[1-6]|blockquote|section|article|header|footer|hr)(?:\s[^>]*)?/?>",
    re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")

_TIME_RANGE_ALIASES: Dict[str, str] = {
    "d": "day",
    "day": "day",
    "w": "week",
    "week": "week",
    "m": "month",
    "month": "month",
    "y": "year",
    "year": "year",
}
_DDG_TIMELIMIT_MAP: Dict[str, str] = {
    "day": "d",
    "week": "w",
    "month": "m",
    "year": "y",
}
_GNEWS_WHEN_MAP: Dict[str, str] = {
    "day": "1d",
    "week": "7d",
    "month": "30d",
    "year": "1y",
}
_DDG_BLOCK_MARKERS: Tuple[str, ...] = (
    "anomaly-modal",
    "bots use duckduckgo",
    "challenge-form",
    "please complete the following challenge",
    "g-recaptcha",
    "cf-turnstile",
    "hcaptcha",
)

# 記憶體 TTL 快取：key = (normalized_query, topic, time_range, max_results) -> (expires_at, payload)
_SEARCH_CACHE: Dict[Tuple[str, str, str, int], Tuple[float, Dict[str, Any]]] = {}
_SEARCH_SEMAPHORE = asyncio.Semaphore(3)


def clear_web_search_cache() -> None:
    """清除網路搜尋記憶體快取（供測試或手動重整使用）。"""
    _SEARCH_CACHE.clear()


def _has_cjk(text: str) -> bool:
    """判斷字串是否包含中日韓文字，用於自動切換地區與語系。"""
    return bool(_CJK_RE.search(text or ""))


def _clean_text(text: Any, max_len: int) -> str:
    """清理 HTML 實體、標籤與多餘空白並限制最大字元數。"""
    if text is None:
        return ""
    raw = html.unescape(str(text))
    raw = _BLOCK_HTML_TAG_RE.sub(" ", raw)
    raw = _HTML_TAG_RE.sub("", raw)
    cleaned = _SPACE_RE.sub(" ", raw).strip()
    if max_len > 0 and len(cleaned) > max_len:
        if max_len <= 1:
            return cleaned[:max_len]
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _sanitize_http_url(url: Any, *, _depth: int = 0) -> str:
    """僅保留安全的 http/https 網址，並還原 DuckDuckGo 轉址與排除廣告連結。"""
    if _depth > 2 or url is None:
        return ""
    raw = str(url).strip()
    if not raw or any(ch in raw for ch in ("\r", "\n", "\x00")):
        return ""
    if raw.startswith("//"):
        raw = "https:" + raw

    try:
        parsed = urlparse(raw)
    except ValueError:
        return ""

    host = (parsed.netloc or "").lower()
    if not host:
        return ""

    if host.endswith("duckduckgo.com"):
        path = parsed.path or ""
        if path.startswith("/y.js"):
            return ""
        if path.startswith("/l/"):
            qs = parse_qs(parsed.query)
            target_list = qs.get("uddg")
            if not target_list or not target_list[0]:
                return ""
            return _sanitize_http_url(target_list[0], _depth=_depth + 1)

    if parsed.scheme.lower() not in ("http", "https"):
        return ""
    return raw


def _normalize_time_range(raw: Any) -> Optional[str]:
    """將時間範圍參數正規化為 day / week / month / year；無效則回傳 None。"""
    if raw is None or isinstance(raw, bool):
        return None
    key = str(raw).strip().lower()
    return _TIME_RANGE_ALIASES.get(key)


def _normalize_topic(raw: Any) -> str:
    """將搜尋主題正規化為 general 或 news（預設 general）。"""
    key = str(raw or "general").strip().lower()
    return "news" if key == "news" else "general"


def _clamp_max_results(raw: Any) -> int:
    """將回傳筆數限制於 1 ~ MAX_RESULTS_LIMIT 之間。"""
    if raw is None or isinstance(raw, bool):
        return DEFAULT_MAX_RESULTS
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_MAX_RESULTS
    return max(1, min(MAX_RESULTS_LIMIT, val))


def _is_ddg_blocked_html(html_text: str) -> bool:
    """偵測 DuckDuckGo HTML 是否回傳反爬蟲／驗證挑戰頁面。"""
    lower = (html_text or "").lower()
    return any(marker in lower for marker in _DDG_BLOCK_MARKERS)


class _DDGHtmlParser(HTMLParser):
    """使用標準庫 HTMLParser 解析 DuckDuckGo HTML 搜尋結果，略過廣告區塊。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: List[Dict[str, str]] = []
        self._ad_depth: int = 0
        self._tag_stack: List[bool] = []
        self._in_title: bool = False
        self._title_tag: str = ""
        self._title_href: str = ""
        self._title_parts: List[str] = []
        self._in_snippet: bool = False
        self._snippet_tag: str = ""
        self._snippet_parts: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        classes = set(attr_map.get("class", "").split())
        is_ad_div = tag == "div" and "result--ad" in classes
        if tag == "div":
            self._tag_stack.append(is_ad_div)
            if is_ad_div:
                self._ad_depth += 1

        if self._ad_depth > 0:
            return

        if "result__a" in classes:
            self._in_title = True
            self._title_tag = tag
            self._title_href = attr_map.get("href", "")
            self._title_parts = []
        elif "result__snippet" in classes and self.items:
            self._in_snippet = True
            self._snippet_tag = tag
            self._snippet_parts = []

    def handle_endtag(self, tag: str) -> None:
        if self._in_title and tag == self._title_tag:
            title = "".join(self._title_parts).strip()
            href = self._title_href.strip()
            if title or href:
                self.items.append({"title": title, "url": href, "snippet": ""})
            self._in_title = False
            self._title_tag = ""
            self._title_href = ""
            self._title_parts = []
        if self._in_snippet and tag == self._snippet_tag:
            snippet = "".join(self._snippet_parts).strip()
            if self.items and not self.items[-1].get("snippet"):
                self.items[-1]["snippet"] = snippet
            self._in_snippet = False
            self._snippet_tag = ""
            self._snippet_parts = []

        if tag == "div" and self._tag_stack:
            was_ad = self._tag_stack.pop()
            if was_ad:
                self._ad_depth = max(0, self._ad_depth - 1)

    def handle_data(self, data: str) -> None:
        if self._ad_depth > 0:
            return
        if self._in_title:
            self._title_parts.append(data)
        elif self._in_snippet:
            self._snippet_parts.append(data)


def _normalize_results(raw_results: Iterable[Mapping[str, Any]], max_results: int) -> List[Dict[str, Any]]:
    """統一整理搜尋結果欄位格式、過濾非法網址並依網址去重。"""
    normalized: List[Dict[str, Any]] = []
    seen_urls: set[str] = set()

    for item in raw_results:
        if not isinstance(item, Mapping):
            continue
        url = _sanitize_http_url(item.get("url") or item.get("href") or item.get("link"))
        if not url:
            continue
        url_key = url.casefold()
        if url_key in seen_urls:
            continue
        seen_urls.add(url_key)

        title = _clean_text(item.get("title"), MAX_TITLE_CHARS) or url
        snippet = _clean_text(
            item.get("snippet") or item.get("body") or item.get("content") or item.get("description"),
            MAX_SNIPPET_CHARS,
        )
        entry: Dict[str, Any] = {
            "title": title,
            "url": url,
            "snippet": snippet,
        }
        source = _clean_text(item.get("source"), 60)
        if source:
            entry["source"] = source
        published_at = _clean_text(item.get("published_at") or item.get("date") or item.get("publishedDate"), 60)
        if published_at:
            entry["published_at"] = published_at

        normalized.append(entry)
        if len(normalized) >= max_results:
            break

    return normalized


def _parse_ddg_html_results(html_text: str, max_results: int = DEFAULT_MAX_RESULTS) -> List[Dict[str, Any]]:
    """解析 DuckDuckGo HTML 搜尋頁面為標準結果清單。"""
    if not html_text:
        return []
    parser = _DDGHtmlParser()
    parser.feed(html_text)
    parser.close()
    return _normalize_results(parser.items, max_results)


def _parse_google_news_rss(xml_text: str, max_results: int = DEFAULT_MAX_RESULTS) -> List[Dict[str, Any]]:
    """解析 Google News RSS XML 並萃取出新聞標題、連結、來源與發布時間。"""
    if not xml_text:
        return []
    raw_bytes = xml_text.encode("utf-8", errors="ignore")
    if len(raw_bytes) > MAX_XML_BYTES:
        return []
    upper_prefix = xml_text[:4096].upper()
    if "<!DOCTYPE" in upper_prefix or "<!ENTITY" in upper_prefix:
        return []

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []

    raw_items: List[Dict[str, Any]] = []
    for item_el in root.findall(".//item"):
        title = (item_el.findtext("title") or "").strip()
        link = (item_el.findtext("link") or "").strip()
        pub_date = (item_el.findtext("pubDate") or "").strip()
        desc = (item_el.findtext("description") or "").strip()
        source_el = item_el.find("source")
        source_name = (source_el.text or "").strip() if source_el is not None and source_el.text else ""
        snippet = desc or (f"{source_name} · {pub_date}" if source_name and pub_date else source_name or pub_date)
        raw_items.append(
            {
                "title": title,
                "url": link,
                "snippet": snippet,
                "source": source_name,
                "published_at": pub_date,
            }
        )
    return _normalize_results(raw_items, max_results)


def _parse_wikipedia_search_payload(
    payload: Any,
    *,
    lang: str,
    max_results: int = DEFAULT_MAX_RESULTS,
) -> List[Dict[str, Any]]:
    """解析 MediaWiki Search API JSON 回應。"""
    if not isinstance(payload, Mapping):
        return []
    query_obj = payload.get("query")
    if not isinstance(query_obj, Mapping):
        return []
    search_list = query_obj.get("search")
    if not isinstance(search_list, list):
        return []

    raw_items: List[Dict[str, Any]] = []
    for item in search_list:
        if not isinstance(item, Mapping):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        slug = quote(title.replace(" ", "_"), safe="/:()")
        url = f"https://{lang}.wikipedia.org/wiki/{slug}"
        raw_items.append(
            {
                "title": title,
                "url": url,
                "snippet": item.get("snippet") or "",
                "source": f"Wikipedia ({lang})",
            }
        )
    return _normalize_results(raw_items, max_results)


def _parse_ddg_instant_answer(payload: Any, max_results: int = DEFAULT_MAX_RESULTS) -> List[Dict[str, Any]]:
    """解析 DuckDuckGo Instant Answer API JSON 回應。"""
    if not isinstance(payload, Mapping):
        return []

    raw_items: List[Dict[str, Any]] = []
    abstract_text = str(payload.get("AbstractText") or "").strip()
    abstract_url = str(payload.get("AbstractURL") or "").strip()
    if abstract_text and abstract_url:
        raw_items.append(
            {
                "title": payload.get("Heading") or payload.get("AbstractSource") or "DuckDuckGo 摘要",
                "url": abstract_url,
                "snippet": abstract_text,
                "source": payload.get("AbstractSource") or "DuckDuckGo Instant",
            }
        )

    def _collect_topic(topic_entry: Any) -> None:
        if not isinstance(topic_entry, Mapping):
            return
        nested = topic_entry.get("Topics")
        if isinstance(nested, list):
            for sub in nested:
                _collect_topic(sub)
            return
        first_url = str(topic_entry.get("FirstURL") or "").strip()
        text = str(topic_entry.get("Text") or "").strip()
        if first_url and text:
            title_part = text.split(" - ", 1)[0].strip() or text
            raw_items.append(
                {
                    "title": title_part,
                    "url": first_url,
                    "snippet": text,
                    "source": "DuckDuckGo Instant",
                }
            )

    related = payload.get("RelatedTopics")
    if isinstance(related, list):
        for entry in related:
            _collect_topic(entry)

    return _normalize_results(raw_items, max_results)


def _get_cached_result(key: Tuple[str, str, str, int]) -> Optional[Dict[str, Any]]:
    """讀取未過期的快取搜尋結果並回傳淺拷貝。"""
    entry = _SEARCH_CACHE.get(key)
    if entry is None:
        return None
    expires_at, payload = entry
    if time.monotonic() >= expires_at:
        _SEARCH_CACHE.pop(key, None)
        return None
    copied = dict(payload)
    copied["cached"] = True
    copied["results"] = [dict(r) for r in (payload.get("results") or [])]
    return copied


def _set_cached_result(key: Tuple[str, str, str, int], payload: Dict[str, Any]) -> None:
    """寫入搜尋結果快取並維持最大容量上限。"""
    while len(_SEARCH_CACHE) >= WEB_SEARCH_CACHE_MAX_SIZE:
        oldest_key = next(iter(_SEARCH_CACHE))
        _SEARCH_CACHE.pop(oldest_key, None)
    stored = dict(payload)
    stored["cached"] = False
    stored["results"] = [dict(r) for r in (payload.get("results") or [])]
    _SEARCH_CACHE[key] = (time.monotonic() + WEB_SEARCH_CACHE_TTL, stored)


def _create_http_session(*, headers: Optional[Dict[str, str]] = None) -> aiohttp.ClientSession:
    """建立啟用 TLS 憑證驗證與統一逾時設定的 aiohttp ClientSession。"""
    connector = aiohttp.TCPConnector(ssl=create_verified_ssl_context())
    timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
    return aiohttp.ClientSession(connector=connector, timeout=timeout, headers=headers)


async def _search_via_searxng(
    query: str,
    *,
    topic: str,
    time_range: Optional[str],
    max_results: int,
    base_url: str,
) -> List[Dict[str, Any]]:
    """透過使用者自訂的 SearXNG JSON API 搜尋（僅在設定 SEARXNG_URL 時使用）。"""
    clean_base = _sanitize_http_url(base_url)
    if not clean_base:
        raise RuntimeError("SEARXNG_URL 格式無效（僅允許 http/https）")

    endpoint = clean_base.rstrip("/") + "/search"
    params: Dict[str, str] = {"q": query, "format": "json"}
    if topic == "news":
        params["categories"] = "news"
    if time_range:
        params["time_range"] = time_range

    async with _create_http_session(headers=_BROWSER_HEADERS) as session:
        async with session.get(endpoint, params=params) as resp:
            if resp.status != 200:
                raise RuntimeError(f"SearXNG HTTP {resp.status}")
            data = await resp.json(content_type=None)

    items = data.get("results") if isinstance(data, Mapping) else None
    if not isinstance(items, list):
        return []
    return _normalize_results(
        [
            {
                "title": it.get("title"),
                "url": it.get("url"),
                "snippet": it.get("content") or it.get("snippet") or "",
                "source": it.get("engine") or "SearXNG",
                "published_at": it.get("publishedDate"),
            }
            for it in items
            if isinstance(it, Mapping)
        ],
        max_results,
    )


async def _search_via_tavily(
    query: str,
    *,
    topic: str,
    time_range: Optional[str],
    max_results: int,
    api_key: str,
) -> List[Dict[str, Any]]:
    """透過可選的 Tavily REST API 搜尋（僅在設定 TAVILY_API_KEY 時使用）。"""
    payload: Dict[str, Any] = {
        "api_key": api_key,
        "query": query,
        "topic": topic,
        "max_results": max_results,
    }
    if time_range:
        payload["time_range"] = time_range

    async with _create_http_session(headers={"Accept": "application/json"}) as session:
        async with session.post("https://api.tavily.com/search", json=payload) as resp:
            if resp.status != 200:
                raise RuntimeError(f"Tavily HTTP {resp.status}")
            data = await resp.json(content_type=None)

    items = data.get("results") if isinstance(data, Mapping) else None
    if not isinstance(items, list):
        return []
    return _normalize_results(
        [
            {
                "title": it.get("title"),
                "url": it.get("url"),
                "snippet": it.get("content") or it.get("snippet") or "",
                "source": "Tavily",
                "published_at": it.get("published_date"),
            }
            for it in items
            if isinstance(it, Mapping)
        ],
        max_results,
    )


async def _search_via_ddgs(
    query: str,
    *,
    topic: str,
    time_range: Optional[str],
    max_results: int,
) -> List[Dict[str, Any]]:
    """透過 ddgs 多引擎元搜尋套件執行免費網路或新聞搜尋。"""
    if DDGS is None:
        raise RuntimeError("ddgs 套件尚未安裝")

    region = "tw-tzh" if _has_cjk(query) else "wt-wt"
    timelimit = _DDG_TIMELIMIT_MAP.get(time_range) if time_range else None

    def _run_sync() -> List[Dict[str, Any]]:
        client = DDGS(timeout=int(REQUEST_TIMEOUT))
        if hasattr(client, "__enter__") and hasattr(client, "__exit__"):
            with client as ddgs:
                if topic == "news":
                    return list(
                        ddgs.news(query, region=region, timelimit=timelimit, max_results=max_results) or []
                    )
                return list(
                    ddgs.text(
                        query,
                        region=region,
                        timelimit=timelimit,
                        max_results=max_results,
                        backend="auto",
                    )
                    or []
                )
        if topic == "news":
            return list(client.news(query, region=region, timelimit=timelimit, max_results=max_results) or [])
        return list(
            client.text(
                query,
                region=region,
                timelimit=timelimit,
                max_results=max_results,
                backend="auto",
            )
            or []
        )

    coro = asyncio.to_thread(_run_sync)
    try:
        asyncio.get_running_loop()
        raw_items = await asyncio.wait_for(coro, timeout=REQUEST_TIMEOUT + 2.0)
    except RuntimeError:
        raw_items = await coro
    return _normalize_results(
        [
            {
                "title": it.get("title"),
                "url": it.get("href") or it.get("url"),
                "snippet": it.get("body") or it.get("snippet") or "",
                "source": it.get("source"),
                "published_at": it.get("date"),
            }
            for it in (raw_items or [])
            if isinstance(it, Mapping)
        ],
        max_results,
    )


async def _search_via_ddg_html(
    query: str,
    *,
    time_range: Optional[str],
    max_results: int,
) -> List[Dict[str, Any]]:
    """備援引擎：查詢 DuckDuckGo HTML 端點（遇限流或驗證挑戰頁立即切換，絕不繞過）。"""
    form_data: Dict[str, str] = {
        "q": query,
        "kl": "tw-tzh" if _has_cjk(query) else "wt-wt",
    }
    if time_range and time_range in _DDG_TIMELIMIT_MAP:
        form_data["df"] = _DDG_TIMELIMIT_MAP[time_range]

    headers = dict(_BROWSER_HEADERS)
    headers["Referer"] = "https://duckduckgo.com/"
    async with _create_http_session(headers=headers) as session:
        async with session.post("https://html.duckduckgo.com/html/", data=form_data) as resp:
            if resp.status in (202, 403, 429):
                raise RuntimeError(f"DuckDuckGo HTML 暫時受限（HTTP {resp.status}）")
            if resp.status != 200:
                raise RuntimeError(f"DuckDuckGo HTML HTTP {resp.status}")
            html_text = await resp.text(errors="replace")

    if _is_ddg_blocked_html(html_text):
        raise RuntimeError("DuckDuckGo HTML 回傳驗證挑戰頁，已自動切換備援引擎")

    return _parse_ddg_html_results(html_text, max_results)


async def _search_via_google_news_rss(
    query: str,
    *,
    time_range: Optional[str],
    max_results: int,
) -> List[Dict[str, Any]]:
    """免費新聞備援引擎：查詢 Google News RSS 並以 XML 解析。"""
    q_expr = query
    if time_range and time_range in _GNEWS_WHEN_MAP:
        q_expr = f"{query} when:{_GNEWS_WHEN_MAP[time_range]}"

    if _has_cjk(query):
        params = {"q": q_expr, "hl": "zh-TW", "gl": "TW", "ceid": "TW:zh-Hant"}
    else:
        params = {"q": q_expr, "hl": "en-US", "gl": "US", "ceid": "US:en"}

    async with _create_http_session(headers=_BROWSER_HEADERS) as session:
        async with session.get("https://news.google.com/rss/search", params=params) as resp:
            if resp.status != 200:
                raise RuntimeError(f"Google News RSS HTTP {resp.status}")
            raw_bytes = await resp.content.read(MAX_XML_BYTES + 1)

    if len(raw_bytes) > MAX_XML_BYTES:
        raise RuntimeError("Google News RSS 回應體積超過上限")
    xml_text = raw_bytes.decode("utf-8", errors="replace")
    return _parse_google_news_rss(xml_text, max_results)


async def _search_via_wikipedia(
    query: str,
    *,
    max_results: int,
) -> List[Dict[str, Any]]:
    """免費百科備援引擎：查詢 Wikipedia MediaWiki JSON Search API。"""
    langs = ("zh", "en") if _has_cjk(query) else ("en", "zh")
    async with _create_http_session(headers=_WIKI_HEADERS) as session:
        for lang in langs:
            params = {
                "action": "query",
                "list": "search",
                "srsearch": query,
                "srlimit": str(max_results),
                "format": "json",
                "utf8": "1",
            }
            async with session.get(f"https://{lang}.wikipedia.org/w/api.php", params=params) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"Wikipedia ({lang}) HTTP {resp.status}")
                payload = await resp.json(content_type=None)
            parsed = _parse_wikipedia_search_payload(payload, lang=lang, max_results=max_results)
            if parsed:
                return parsed
    return []


async def _search_via_ddg_instant(
    query: str,
    *,
    max_results: int,
) -> List[Dict[str, Any]]:
    """免費實體知識備援引擎：查詢 DuckDuckGo Instant Answer 官方 JSON API。"""
    params = {
        "q": query,
        "format": "json",
        "no_html": "1",
        "skip_disambig": "1",
    }
    async with _create_http_session(headers=_WIKI_HEADERS) as session:
        async with session.get("https://api.duckduckgo.com/", params=params) as resp:
            if resp.status != 200:
                raise RuntimeError(f"DuckDuckGo Instant HTTP {resp.status}")
            payload = await resp.json(content_type=None)
    return _parse_ddg_instant_answer(payload, max_results)


async def web_search(
    query: str,
    *,
    topic: str = "general",
    time_range: Optional[str] = None,
    max_results: int = DEFAULT_MAX_RESULTS,
) -> Dict[str, Any]:
    """執行免費多後端容錯網路搜尋，依設定與主題自動降級並快取非空結果。"""
    clean_query = _SPACE_RE.sub(" ", str(query or "")).strip()[:MAX_QUERY_CHARS]
    norm_topic = _normalize_topic(topic)
    norm_range = _normalize_time_range(time_range)
    clamped_max = _clamp_max_results(max_results)

    if not clean_query:
        return {
            "ok": False,
            "query": "",
            "topic": norm_topic,
            "error": "請提供有效的搜尋關鍵字。",
            "tried_engines": [],
        }

    cache_key = (clean_query.casefold(), norm_topic, norm_range or "", clamped_max)
    cached_hit = _get_cached_result(cache_key)
    if cached_hit is not None:
        return cached_hit

    backends: List[Tuple[str, Any]] = []
    searxng_url = (os.getenv("SEARXNG_URL") or "").strip()
    if searxng_url:
        backends.append(
            (
                "searxng",
                lambda q=clean_query, t=norm_topic, tr=norm_range, mr=clamped_max, u=searxng_url: _search_via_searxng(
                    q, topic=t, time_range=tr, max_results=mr, base_url=u
                ),
            )
        )

    tavily_key = (os.getenv("TAVILY_API_KEY") or "").strip()
    if tavily_key:
        backends.append(
            (
                "tavily",
                lambda q=clean_query, t=norm_topic, tr=norm_range, mr=clamped_max, k=tavily_key: _search_via_tavily(
                    q, topic=t, time_range=tr, max_results=mr, api_key=k
                ),
            )
        )

    backends.append(
        (
            "ddgs",
            lambda q=clean_query, t=norm_topic, tr=norm_range, mr=clamped_max: _search_via_ddgs(
                q, topic=t, time_range=tr, max_results=mr
            ),
        )
    )

    if norm_topic == "news":
        backends.extend(
            [
                (
                    "google_news_rss",
                    lambda q=clean_query, tr=norm_range, mr=clamped_max: _search_via_google_news_rss(
                        q, time_range=tr, max_results=mr
                    ),
                ),
                (
                    "ddg_html",
                    lambda q=clean_query, tr=norm_range, mr=clamped_max: _search_via_ddg_html(
                        q, time_range=tr, max_results=mr
                    ),
                ),
            ]
        )
    else:
        backends.extend(
            [
                (
                    "ddg_html",
                    lambda q=clean_query, tr=norm_range, mr=clamped_max: _search_via_ddg_html(
                        q, time_range=tr, max_results=mr
                    ),
                ),
                (
                    "wikipedia",
                    lambda q=clean_query, mr=clamped_max: _search_via_wikipedia(q, max_results=mr),
                ),
                (
                    "ddg_instant",
                    lambda q=clean_query, mr=clamped_max: _search_via_ddg_instant(q, max_results=mr),
                ),
            ]
        )

    tried_engines: List[str] = []
    errors: List[str] = []
    last_ok_engine: Optional[str] = None

    async with _SEARCH_SEMAPHORE:
        for engine_name, fn in backends:
            tried_engines.append(engine_name)
            try:
                results = await fn()
            except Exception as exc:
                errors.append(f"{engine_name}: {redact_secrets(exc)}")
                continue

            last_ok_engine = engine_name
            if results:
                payload = {
                    "ok": True,
                    "query": clean_query,
                    "topic": norm_topic,
                    "engine": engine_name,
                    "cached": False,
                    "count": len(results),
                    "results": results,
                }
                _set_cached_result(cache_key, payload)
                return payload

    if last_ok_engine is not None:
        return {
            "ok": True,
            "query": clean_query,
            "topic": norm_topic,
            "engine": last_ok_engine,
            "cached": False,
            "count": 0,
            "results": [],
        }

    err_summary = "；".join(errors) if errors else "目前沒有可用的搜尋後端。"
    return {
        "ok": False,
        "query": clean_query,
        "topic": norm_topic,
        "error": redact_secrets(err_summary),
        "tried_engines": tried_engines,
    }
