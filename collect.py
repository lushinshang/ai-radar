"""收集公開資訊的「日期、標題、連結」。不抓任何文章內頁。

每個來源獨立執行：一個失敗只記在 status.json，其他照跑。

用法：python3 collect.py --out incoming [--only openai,cna]
"""
import argparse
import datetime as dt
import email.utils
import html
import glob
import math
from html.parser import HTMLParser
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from zoneinfo import ZoneInfo

import rules

UA = "intel-link-collector/1.0"  # 誠實標示為自動程式；不放個人或專案資訊
DELAY = 1.5
TIMEOUT = 40
TPE = ZoneInfo("Asia/Taipei")
_last = [0.0]
MAX_BYTES = 50_000_000  # 單一回應（解壓後）上限


def decode(raw, limit=MAX_BYTES):
    """有些站（deepmind.google）不管我們有沒有要求都回 gzip；不解壓會讀到亂碼。解壓後超過上限就拒絕，避免壓縮炸彈。"""
    if len(raw) > limit:
        raise ValueError("回應過大")
    if raw[:2] == b"\x1f\x8b":
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        raw = d.decompress(raw, limit)
        if d.unconsumed_tail:
            raise ValueError("解壓後回應過大")
    return raw.decode("utf-8-sig", "replace")


def get(url, data=None, headers=None, tries=2, timeout=TIMEOUT):
    """失敗一律丟例外，由 main 記到該來源的狀態。"""
    for i in range(tries):
        wait = DELAY - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            h = {"User-Agent": UA, **(headers or {})}
            auth = h.pop("Authorization", None)
            req = urllib.request.Request(url, data=data, headers=h)
            if auth:
                req.add_unredirected_header("Authorization", auth)  # 轉址時不把 token 帶給別的主機
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return decode(r.read(MAX_BYTES + 1))
        except urllib.error.HTTPError as e:
            if i == tries - 1 or e.code not in (429, 500, 502, 503, 504):
                raise
            time.sleep(15)
        except OSError:
            if i == tries - 1:
                raise
            time.sleep(5)


def clean(s):
    return " ".join(html.unescape(re.sub(r"<!\[CDATA\[|\]\]>|<[^>]+>", "", s)).split())


def social_title(text, limit=80):
    text = " ".join(re.sub(r"https?://t\.co/[^\s]+", "", text, flags=re.I).split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if re.match(r"[A-Za-z0-9_]", text[limit]) and re.search(r"[A-Za-z0-9_]$", cut):
        boundary = cut.rfind(" ")
        if boundary > 0:
            cut = cut[:boundary]
    return cut.rstrip() + "…"


def tag(block, name):
    m = re.search(rf"<{name}(?:\s[^>]*)?>(.*?)</{name}>", block, re.S)  # 標籤名要完整：p 不能命中 <path>
    return clean(m.group(1)) if m else ""


def rec(source, date, title, url, **extra):
    original = url
    url = rules.clean_url(url)
    if extra.get("id") == original:
        extra["id"] = url
    return {"id": extra.pop("id", url), "date": date, "source": source, "title": title, "url": url, **extra}


def openai_dev(_, days=60):
    """OpenAI 開發者部落格：RSS 不含部落格文章，只能解析列表頁。列表日期多半沒有年份，依「由新到舊」的順序推算。"""
    text = get("https://developers.openai.com/blog")
    today = dt.datetime.now(TPE).date()
    since = today - dt.timedelta(days=days)
    out, prev = {}, today + dt.timedelta(days=1)
    for m in re.finditer(r'<a\b[^>]*?href="(/blog/[a-z0-9-]+)/?"[^>]*>(.*?)</a>', text, re.S):
        chunks = [c for c in (html.unescape(x).strip() for x in re.split(r"<[^>]+>", m[2])) if c]
        for i, c in enumerate(chunks[:-1]):
            hit = re.fullmatch(r"([A-Z][a-z]{2} \d{1,2})(?:, (20\d\d))?", c)
            if hit:
                break
        else:
            continue  # 導覽列的連結沒有日期
        year = int(hit[2] or prev.year)
        d = dt.datetime.strptime(f"{hit[1]} {year}", "%b %d %Y").date()
        if not hit[2] and d > prev + dt.timedelta(days=31):  # 往下讀日期反而大幅變新＝跨到前一年（小幅亂序不算）
            d = d.replace(year=year - 1)
        prev = d
        u = "https://developers.openai.com" + m[1]
        out.setdefault(u, rec("OpenAI Developers", d.isoformat(), " ".join(chunks[i + 1].split()), u))
    if not out:
        raise ValueError("開發者部落格讀不到任何文章，版面可能改了")
    return [r for r in out.values() if r["date"] >= since.isoformat()], len(out)


class AisiCards(HTMLParser):
    def __init__(self):
        super().__init__()
        self.cards, self.card, self.div_depth, self.field = [], None, 0, None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "div":
            if self.card is None and "work-card-wrapper" in attrs.get("class", "").split():
                self.card, self.div_depth = {}, 0
            if self.card is not None:
                self.div_depth += 1
        if self.card is not None:
            if tag == "a" and re.fullmatch(r"/blog/[^/?#]+/?", attrs.get("href", "")):
                self.card.setdefault("href", attrs["href"].rstrip("/"))
            if attrs.get("fs-list-field") in ("title", "date"):
                self.field = (attrs["fs-list-field"], tag)
                self.card.setdefault(self.field[0], "")

    def handle_endtag(self, tag):
        if self.card is None:
            return
        if self.field and tag == self.field[1]:
            self.field = None
        if tag == "div":
            self.div_depth -= 1
            if not self.div_depth:
                self.cards.append(self.card)
                self.card = None

    def handle_data(self, data):
        if self.card is not None and self.field:
            self.card[self.field[0]] += data


def aisi(_, days=60):
    parser = AisiCards()
    parser.feed(get("https://www.aisi.gov.uk/blog"))
    if not parser.cards:
        raise ValueError("部落格讀不到任何卡片")
    since = (dt.datetime.now(TPE).date() - dt.timedelta(days=days)).isoformat()
    out, valid = {}, 0
    for c in parser.cards:
        title, date, href = " ".join(c.get("title", "").split()), c.get("date", "").strip(), c.get("href")
        if not title or not date or not href:
            continue
        try:
            date = dt.datetime.strptime(date, "%b %d, %Y").date().isoformat()
        except ValueError:
            continue
        valid += 1
        url = "https://www.aisi.gov.uk" + href
        out.setdefault(url, rec("UK AI Security Institute", date, title, url))
    if valid < len(parser.cards) / 2:
        raise ValueError("部落格多數卡片缺標題、連結或日期")
    return [r for r in out.values() if r["date"] >= since], len(out)


def anthropic(_, days=60):
    """Anthropic 的 news 與 research 列表頁（沒有 RSS）：讀頁面內嵌資料的標題、日期、網址。"""
    base = "https://www.anthropic.com"
    paths = {u.rsplit("/", 1)[1]: u for u in re.findall(r"<loc>(%s/(?:news|research)/[^<]+?)/?</loc>" % base, get(base + "/sitemap.xml"))}
    since = (dt.datetime.now(TPE).date() - dt.timedelta(days=days)).isoformat()
    dec, out, parsed = json.JSONDecoder(), {}, set()
    for section in ("news", "research"):
        chunks = re.findall(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)', get(f"{base}/{section}"))
        text = "".join(json.loads(f'"{c}"') for c in chunks)
        count = 0
        for m in re.finditer(r'"publishedOn":', text):
            i = m.start()
            for _try in range(40):  # 往前找包住這個欄位的最近一層物件
                i = text.rfind("{", 0, i)
                if i < 0:
                    break
                try:
                    o, end = dec.raw_decode(text, i)
                except ValueError:
                    continue
                if end > m.start() and "publishedOn" in o:
                    slug = o.get("slug")
                    slug = slug.get("current") if isinstance(slug, dict) else slug
                    d, title = str(o["publishedOn"])[:10], o.get("title")
                    if slug and isinstance(title, str) and title.strip() and re.fullmatch(r"\d{4}-\d\d-\d\d", d):
                        count += 1
                        parsed.add(slug)
                        link = o.get("directoryUrl") or o.get("linkedUrl")
                        u = urllib.parse.urljoin(base, link) if link else paths.get(slug, f"{base}/{section}/{slug}")
                        if d >= since:
                            out.setdefault(slug, rec("Anthropic", d, " ".join(title.split()), u))
                    break
        if not count:
            raise ValueError(f"{section} 頁讀不到任何文章，版面可能改了")
    return list(out.values()), len(parsed)


def sitemap(source, url):
    blocks = re.findall(r"<url>(.*?)</url>", get(url), re.S)
    if not blocks:
        raise ValueError("sitemap 沒有任何 <url>")
    out, valid = [], 0
    for b in blocks:
        u, t, d = tag(b, "loc"), tag(b, "news:title"), tag(b, "news:publication_date")[:10]
        if u and t and d:
            valid += 1
            # 晶片與股價新聞常只提輝達或算力，不算 AI 消息
            if rules.AI.search(rules.CHIP.sub("", t)) and rules.relevant(t):
                out.append(rec(source, d, t, u))
    if valid < len(blocks) / 2:  # 欄位改名時會整批讀不到，要算失敗而不是「0 筆」
        raise ValueError(f"sitemap 格式可能改了：{len(blocks)} 項只讀得到 {valid} 項")
    return out, valid


def feed_date(s):
    """RSS／Atom 的各種日期寫法 → 臺北日期字串；讀不懂回空字串。"""
    s = s.strip()
    d = None
    try:
        d = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError):
        pass
    if d is None:
        try:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            try:
                d = dt.datetime.strptime(s, "%b %d, %Y %H:%M:%S%z")
            except ValueError:
                return ""
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(TPE).date().isoformat()


def _parse_feed(url):
    """抓取並解析 RSS／Atom 項目，回傳 ([(item_xml, url, title, date), ...], 總項數)；格式異常丟 ValueError。"""
    text = get(url)
    items = re.findall(r"<item\b[^>]*>.*?</item>|<entry\b[^>]*>.*?</entry>", text, re.S)
    if not items:
        raise ValueError("feed 沒有任何 <item>／<entry>")
    rows = []
    for it in items:
        m = re.search(r"<link[^>]*\bhref=\"([^\"]+)\"", it)  # Atom
        u = html.unescape(m.group(1)) if m else (tag(it, "link") or tag(it, "guid"))
        t = tag(it, "title")
        d = ""
        for name in ("pubDate", "published", "updated", "dc:date"):
            d = feed_date(tag(it, name)) if tag(it, name) else ""
            if d:
                break
        if u.startswith("http") and t and d:
            rows.append((it, u, t, d))
    if len(rows) < len(items) / 2:  # 欄位改名時整批讀不到，要算失敗而不是「0 筆」
        raise ValueError(f"feed 格式可能改了：{len(items)} 項只讀得到 {len(rows)} 項")
    return rows, len(items)


def feed(source, url, keep=None, days=14):
    """通用 RSS／Atom：只取近 days 天，標題符合 keep（正規表示式）才留。格式變了就丟例外。"""
    rows, total = _parse_feed(url)
    since = (dt.datetime.now(TPE).date() - dt.timedelta(days=days)).isoformat()
    out = {}
    for _, u, t, d in rows:
        if d >= since and (keep is None or (keep.search(t) and (keep is not rules.AI or rules.relevant(t)))):
            out[u] = rec(source, d, t, u)
    return list(out.values()), total


def bluesky(source, url, days=14):
    items = re.findall(r"<item\b[^>]*>.*?</item>", get(url), re.S)
    if not items:
        raise ValueError("RSS 沒有任何 <item>")
    since = (dt.datetime.now(TPE).date() - dt.timedelta(days=days)).isoformat()
    out, valid, described = {}, 0, 0
    for it in items:
        u, d = tag(it, "link"), feed_date(tag(it, "pubDate"))
        if not u.startswith("http") or not d:
            continue
        valid += 1
        t = tag(it, "description")
        described += bool(t)
        if t and d >= since:
            title = social_title(t)
            if title:
                out[u] = rec(source, d, title, u)
    if valid < len(items) / 2 or not described:
        raise ValueError(f"RSS 格式可能改了：{len(items)} 項只讀得到 {valid} 項")
    return list(out.values()), len(items)


OSINT_URL = "https://lushinshang.github.io/karpathy-osint-feed/feed.json"
X_HANDLES = ("karpathy", "AndrewYNg", "hwchase17", "bcherny", "soumithchintala", "DrJimFan")


def osint(source_id, now=None):
    data = json.loads(get(OSINT_URL))
    if data.get("schema_version") != "1.0":
        raise ValueError("社群 feed 版本不符")
    try:
        generated = dt.datetime.fromisoformat(data["generated_at"].replace("Z", "+00:00"))
        if generated.tzinfo is None:
            generated = generated.replace(tzinfo=dt.timezone.utc)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ValueError("社群 feed 缺少有效的產生時間") from None
    if (now or dt.datetime.now(TPE)).astimezone(dt.timezone.utc) - generated > dt.timedelta(hours=48):
        raise ValueError("社群 feed 已超過 48 小時未更新")
    items = data.get("items")
    if not isinstance(items, list):
        raise ValueError("社群 feed 項目格式不符")
    items = [item for item in items if isinstance(item, dict) and item.get("source_id") == source_id]
    if not items:
        raise ValueError("社群 feed 沒有指定來源的項目")
    handles = {h.lower(): h for h in X_HANDLES}
    if source_id == "x-leaders":
        items = [item for item in items if isinstance(item.get("source_metadata"), dict)
                 and isinstance(item["source_metadata"].get("handle"), str)
                 and item["source_metadata"]["handle"].lower() in handles]
    out, valid = [], 0
    for item in items:
        metadata = item.get("source_metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        content = item.get("summary" if source_id == "x-leaders" else "title")
        title = content.get("original") if isinstance(content, dict) else None
        url, published = item.get("canonical_url"), item.get("published_at")
        if not isinstance(title, str) or not title.strip() or not isinstance(url, str) or not isinstance(published, str):
            continue
        try:
            parsed_url = urllib.parse.urlparse(url)
            date = feed_date(published)
        except ValueError:
            continue
        if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc or not date:
            continue
        if source_id == "x-leaders":
            handle = handles[metadata["handle"].lower()]
            source = f"X（@{handle}）"
            handle = "@" + handle
            title = social_title(title)
        else:
            source, subreddit = item.get("source_name"), metadata.get("subreddit")
            if not isinstance(source, str) or not source.strip() or not isinstance(subreddit, str) or not subreddit.strip():
                continue
            handle = "r/" + subreddit
            title = social_title(title)
        if not title:
            continue
        valid += 1
        out.append(rec(source, date, title, url, handle=handle))
    if not items or valid < len(items) / 2:
        raise ValueError(f"社群 feed 格式可能改了：{len(items)} 項只讀得到 {valid} 項")
    return out, valid


def osint_x(_, now=None):
    return osint("x-leaders", now)


def osint_reddit(_, now=None):
    return osint("reddit-ai", now)


APIFY_HANDLES = ("thsottiaux", "poteto", "mattpocockuk")
APIFY_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
APIFY_LIMITS = "https://api.apify.com/v2/users/me/limits"
APIFY_ACTOR = "https://api.apify.com/v2/acts/feedminer~x-tweet-scraper/run-sync-get-dataset-items?maxItems=20&timeout=150"
APIFY_ACTORS = (
    ("feedminer", APIFY_ACTOR,
     lambda handle, since: {"searchTerms": [f"from:{handle} -filter:replies since:{since}"],
                            "maxItems": 20, "sort": "Latest", "tweetLanguage": "en", "includeReplies": False}),
    ("gentle_cloud", "https://api.apify.com/v2/acts/gentle_cloud~twitter-tweets-scraper/run-sync-get-dataset-items?maxItems=20&timeout=150",
     lambda handle, since: {"start_urls": [{"url": f"https://x.com/{handle}"}],
                            "since_date": since, "result_count": "20"}),
)


APIFY_USAGE = {}  # 最近一次查到的帳號用量，寫進 status.json 給網站說明頁


def apify_since(handle):
    latest = dt.date(2026, 12, 10)
    for path in glob.glob(os.path.join(APIFY_DATA, "social", "*.jsonl")):
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                    if row.get("handle", "").lower() == "@" + handle.lower():
                        latest = max(latest, dt.date.fromisoformat(row["date"]))
                except (ValueError, TypeError, KeyError, AttributeError):
                    continue
    return max(dt.date(2026, 12, 10), latest - dt.timedelta(days=1)).isoformat()


def apify_x(_):
    token = os.environ.get("APIFY_TOKEN", "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", token):
        raise ValueError("APIFY_TOKEN 缺少或格式不正確")
    headers = {"Authorization": "Bearer " + token}
    rows, succeeded = [], 0
    APIFY_USAGE.clear()
    for handle in APIFY_HANDLES:
        try:
            limits = json.loads(get(APIFY_LIMITS, headers=headers, tries=1))["data"]
            used = float(limits["current"]["monthlyUsageUsd"])
            start = dt.date.fromisoformat(limits["monthlyUsageCycle"]["startAt"][:10])
            days = max(1, min(30, (dt.datetime.now(dt.timezone.utc).date() - start).days + 1))
            if math.isfinite(used) and used >= 0:
                APIFY_USAGE.update(at=dt.datetime.now(TPE).strftime("%Y-%m-%d %H:%M"), used=round(used, 4),
                                   cap=round(days * 0.16, 2), start=start.isoformat(),
                                   end=str(limits["monthlyUsageCycle"].get("endAt", ""))[:10],
                                   limit=(limits.get("limits") or {}).get("maxMonthlyUsageUsd"))
            if not math.isfinite(used) or used < 0 or used >= days * 0.16:
                raise ValueError("預算不足")
        except Exception as e:  # noqa: BLE001 — 預算無法確認時停止
            code = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else type(e).__name__
            print(f"::warning title=apify_x::預算檢查未通過：{code}")
            break
        since = apify_since(handle)
        for idx, (actor_name, actor_url, build_payload) in enumerate(APIFY_ACTORS):
            try:
                payload = build_payload(handle, since)
                items = json.loads(get(actor_url, data=json.dumps(payload).encode("utf-8"),
                                       headers={**headers, "Content-Type": "application/json"}, tries=1, timeout=180))
                if not isinstance(items, list):
                    raise ValueError("回應格式不符")
                if len(items) >= 20:
                    print(f"::warning title=apify_x::@{handle}（{actor_name}）的結果可能遭截斷")
                real, account_rows = 0, []
                for item in items:
                    if isinstance(item, dict) and (item.get("noResults") is True or item.get("type") == "mock_tweet" or item.get("isReply") is True):
                        continue
                    real += 1
                    if not isinstance(item, dict):
                        continue
                    url = item.get("url")
                    ident = item.get("id")
                    if not (isinstance(ident, str) and ident.strip()) and isinstance(url, str):
                        m = re.search(r"/status/(\d+)", url)
                        ident = m[1] if m else None
                    title = item.get("text") if isinstance(item.get("text"), str) else item.get("full_text")
                    published = item.get("createdAt") if isinstance(item.get("createdAt"), str) else item.get("created_at")
                    if not isinstance(ident, str) or not ident.strip() or not isinstance(title, str) or not title.strip() or not isinstance(published, str):
                        continue
                    url = url or f"https://x.com/{handle}/status/{ident}"
                    try:
                        parsed_url = urllib.parse.urlsplit(url)
                        date = feed_date(published)
                        if parsed_url.scheme != "https" or parsed_url.netloc.lower() not in ("x.com", "twitter.com") or not date:
                            continue
                    except (ValueError, TypeError, AttributeError):
                        continue
                    title = social_title(title)
                    if not title:
                        continue
                    account_rows.append(rec(f"X（@{handle}）", date, title, url, handle="@" + handle))
                print(f"[apify_x] @{handle}（{actor_name}）回傳 {len(items)} 項，可用 {len(account_rows)} 則", flush=True)
                if len(account_rows) < real / 2:
                    raise ValueError("貼文格式不符")
                if not account_rows and idx + 1 < len(APIFY_ACTORS):
                    print(f"::warning title=apify_x::@{handle}（{actor_name}）無可用貼文，改試 {APIFY_ACTORS[idx + 1][0]}")
                    continue
                rows.extend(account_rows)
                succeeded += 1
                break
            except Exception as e:  # noqa: BLE001 — 主備援失敗時才記警告，保留其他帳號已取得的結果
                code = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else type(e).__name__
                if idx + 1 < len(APIFY_ACTORS):
                    print(f"::warning title=apify_x::@{handle}（{actor_name}）收集失敗：{code}，改試 {APIFY_ACTORS[idx + 1][0]}")
                else:
                    print(f"::warning title=apify_x::@{handle}（{actor_name}）收集失敗：{code}")
    if not rows:  # since 往前多抓一天，至少該重抓到最新一則；三帳號全空＝抓取壞了
        raise ValueError("Apify 沒有收集到任何貼文")
    return rows, succeeded


def ithome(_):
    items = re.findall(r"<item>(.*?)</item>", get("https://www.ithome.com.tw/rss"), re.S)
    if not items:
        raise ValueError("RSS 沒有任何 <item>")
    out = []
    for it in items:
        u = tag(it, "guid") or tag(it, "link")
        pub = tag(it, "pubDate")
        d = pub[:10] if re.match(r"\d{4}-", pub) else email.utils.parsedate_to_datetime(pub).date().isoformat()
        out.append(rec("iThome", d, tag(it, "title"), u))
    if sum(bool(r["id"] and r["title"]) for r in out) < len(out) / 2:
        raise ValueError("RSS 格式可能改了：多數項目缺標題或連結")
    return list({r["id"]: r for r in out if rules.AI.search(r["title"])}.values()), len(items)


def technews(_):
    """科技新報 AI 分類排除離題與成人內容。"""
    rows, total = feed("科技新報 AI", "https://technews.tw/category/ai/feed/")
    return [r for r in rows if rules.relevant(r["title"]) and not rules.ADULT.search(r["title"])], total


def ghtrending(_):
    items = re.findall(r'<article\b[^>]*\bclass=["\'][^"\']*\bBox-row\b[^"\']*["\'][^>]*>.*?</article>',
                       get("https://github.com/trending"), re.S)
    if not items:
        raise ValueError("Trending 沒有任何 repo")
    today = dt.datetime.now(TPE).date().isoformat()
    out, valid, described = [], 0, 0
    for item in items:
        heading = re.search(r"<h2\b[^>]*>(.*?)</h2>", item, re.S)
        link = re.search(r'<a\b[^>]*\bhref=["\'](/[^/"\']+/[^/"\']+?)/?["\']', heading[1]) if heading else None
        if not link:
            continue
        valid += 1
        title = html.unescape(link[1]).lstrip("/")
        description = tag(item, "p")
        described += bool(description)
        if rules.AI.search(re.sub(r"[-_/]", " ", title) + " " + description) and not rules.ADULT.search(title + " " + description):
            url = "https://github.com/" + title
            out.append(rec("GitHub Trending", today, title, url))
    if valid < len(items) / 2 or not described:  # 篩選靠描述，整頁都沒有＝改版
        raise ValueError(f"Trending 版面可能改了：{len(items)} 項只讀得到 {valid} 項")
    return out, len(items)


def youtube(source, url, now=None):
    text = get(url, headers={"Accept-Language": "en-US,en"})
    match = re.search(r"var\s+ytInitialData\s*=\s*", text)
    if not match:
        raise ValueError("找不到 ytInitialData")
    data, _ = json.JSONDecoder().raw_decode(text, match.end())
    now = (now or dt.datetime.now(TPE)).astimezone(TPE)
    # 只收 6 天內：超過後頁面只寫「1w ago」之類，換算的日期會比實際晚最多 6 天
    since = now.date() - dt.timedelta(days=6)
    units = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800, "mo": 2592000, "y": 31536000}
    aliases = {"second": "s", "minute": "m", "hour": "h", "day": "d", "week": "w", "month": "mo", "year": "y"}
    out, parsed, videos = [], 0, 0

    def visit(node):
        nonlocal parsed, videos
        if isinstance(node, list):
            for item in node:
                visit(item)
        elif isinstance(node, dict):
            model = node.get("lockupViewModel")
            if isinstance(model, dict) and model.get("contentType") == "LOCKUP_CONTENT_TYPE_VIDEO":
                metadata = model.get("metadata", {}).get("lockupMetadataViewModel", {})
                videos += 1
                title, video_id = metadata.get("title", {}).get("content"), model.get("contentId")
                rows = metadata.get("metadata", {}).get("contentMetadataViewModel", {}).get("metadataRows", [])
                for row in rows:
                    for part in row.get("metadataParts", []):
                        value = (part.get("text") or {}).get("content", "")
                        m = re.fullmatch(r"(?:(?:Streamed(?:\s+live)?|Premiered)\s+)?(\d+)\s*(mo|[smhdwy]|seconds?|minutes?|hours?|days?|weeks?|months?|years?)\s+ago", value)
                        if m:
                            unit = aliases.get(m[2].rstrip("s"), m[2])
                            date = (now - dt.timedelta(seconds=int(m[1]) * units[unit])).date()
                            if not (isinstance(title, str) and title and isinstance(video_id, str) and video_id):
                                break
                            parsed += 1
                            if date >= since:
                                link = "https://www.youtube.com/watch?v=" + video_id
                                out.append(rec(source, date.isoformat(), title, link))
                            break
                    else:
                        continue
                    break
            for value in node.values():
                visit(value)

    visit(data)
    if not parsed or parsed < videos / 2:
        raise ValueError("YouTube 頁面讀不到有相對時間的影片")
    return out, parsed


def hfpapers(_):
    today = dt.datetime.now(TPE).date()
    out, parsed = [], 0
    for offset in range(7):
        date = (today - dt.timedelta(days=offset)).isoformat()
        url = f"https://huggingface.co/api/daily_papers?date={date}&limit=100"
        try:
            items = json.loads(get(url))
        except urllib.error.HTTPError as e:
            if e.code == 400:
                continue
            raise
        if not isinstance(items, list):
            raise ValueError("daily papers 回應不是陣列")
        for item in items:
            paper = item["paper"]
            if str(paper.get("submittedOnDailyAt", ""))[:10] != date:  # ?date= 失效會讓舊日期永久寫錯
                raise ValueError("daily papers 回應的日期與查詢不符")
            votes = paper["upvotes"]
            title = " ".join(paper["title"].split())
            paper_id = paper["id"]
            if not isinstance(votes, int) or isinstance(votes, bool) or not title or not paper_id:
                raise ValueError("daily papers 欄位格式不符")
            parsed += 1
            if votes >= 10:
                link = f"https://huggingface.co/papers/{paper_id}"
                out.append(rec("HF Daily Papers", date, title, link, upvotes=votes))
    if not parsed:
        raise ValueError("daily papers 沒有任何論文")
    return out, parsed


def informationsecurity(_):
    """資安人：沒有 RSS 也沒有日期。只讀首頁一頁（robots 未禁止），不碰任何文章頁；日期用首次收到的日子。"""
    page = "https://www.informationsecurity.com.tw/main/index.aspx"
    today = dt.datetime.now(TPE).date().isoformat()
    out = {}
    for aid, t in re.findall(r'href="[^"]*article_detail\.aspx\?aid=(\d+)[^"]*"[^>]*>(.*?)</a>', get(page), re.S):
        t = clean(t)
        if t:
            u = f"https://www.informationsecurity.com.tw/article/article_detail.aspx?aid={aid}"
            out[u] = (int(aid), rec("資安人", today, t, u))
    if len(out) < 3:
        raise ValueError(f"首頁只讀到 {len(out)} 則文章連結，版面可能改了")
    return [r for aid, r in out.values() if aid >= ISEC_MIN_AID and rules.AI.search(r["title"])], len(out)


# 資安人沒有發布日，以首次收到日當日期；編號小於此值的是起收日（12/11）以前的舊文
ISEC_MIN_AID = 13613

# 代號, 顯示名稱, RSS／Atom 網址, 是否為綜合來源（要過 AI 關鍵字）
FEEDS = (
    ("openai", "OpenAI", "https://openai.com/news/rss.xml", False),
    ("deepmind", "Google DeepMind", "https://deepmind.google/blog/rss.xml", False),
    ("googleai", "Google AI", "https://blog.google/technology/ai/rss/", False),
    ("gresearch", "Google Research", "https://research.google/blog/rss/", True),
    ("msresearch", "Microsoft Research", "https://www.microsoft.com/en-us/research/feed/", True),
    ("nvidia", "NVIDIA", "https://blogs.nvidia.com/feed/", True),
    ("huggingface", "Hugging Face", "https://huggingface.co/blog/feed.xml", False),
    ("awsml", "AWS Machine Learning", "https://aws.amazon.com/blogs/machine-learning/feed/", False),
    ("simonw", "Simon Willison", "https://simonwillison.net/atom/entries/", False),
    ("karpathy", "Andrej Karpathy", "https://karpathy.bearblog.dev/feed/", False),
    ("raschka", "Sebastian Raschka", "https://magazine.sebastianraschka.com/feed", False),
    ("interconnects", "Interconnects", "https://www.interconnects.ai/feed", False),
    ("lilian", "Lil'Log", "https://lilianweng.github.io/index.xml", False),
    ("hamel", "Hamel Husain", "https://hamel.dev/index.xml", False),
    ("eugeneyan", "Eugene Yan", "https://eugeneyan.com/rss/", False),
    ("latentspace", "Latent Space", "https://www.latent.space/feed", False),
    ("mollick", "One Useful Thing", "https://www.oneusefulthing.org/feed", False),
    ("dwarkesh", "Dwarkesh Podcast", "https://www.dwarkesh.com/feed", False),
    ("importai", "Import AI", "https://jack-clark.net/feed/", False),
    ("zvi", "Zvi Mowshowitz", "https://thezvi.wordpress.com/feed/", False),
    ("cais", "Center for AI Safety", "https://newsletter.safe.ai/feed", False),
    ("embracethered", "Embrace The Red", "https://embracethered.com/blog/index.xml", False),
    ("ihower", "ihower", "https://feeds.feedburner.com/ihower", False),
    ("israynot", "Ray（israynotarray）", "https://israynotarray.com/atom.xml", True),
    ("aihero", "AI Hero", "https://www.aihero.dev/rss.xml", False),
    ("mittr", "MIT Technology Review", "https://www.technologyreview.com/topic/artificial-intelligence/feed", False),
    ("techcrunch", "TechCrunch", "https://techcrunch.com/category/artificial-intelligence/feed/", False),
    ("ieee", "IEEE Spectrum", "https://spectrum.ieee.org/feeds/topic/artificial-intelligence.rss", False),
    ("techxplore", "TechXplore", "https://techxplore.com/rss-feed/machine-learning-ai-news/", False),
    ("verge", "The Verge", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", False),
    ("arstechnica", "Ars Technica", "https://arstechnica.com/ai/feed/", False),
    ("wired", "Wired", "https://www.wired.com/feed/tag/ai/latest/rss", False),
    ("techorange", "科技報橘", "https://techorange.com/feed/", True),
    ("trendtw", "趨勢科技", "https://blog.trendmicro.com.tw/?feed=rss2", True),
    ("thn", "The Hacker News", "https://feeds.feedburner.com/TheHackersNews", True),
    ("unit42", "Unit 42", "https://unit42.paloaltonetworks.com/feed/", True),
    ("nist", "NIST", "https://www.nist.gov/news-events/news/rss.xml", True),
    ("owasp_genai", "OWASP GenAI", "https://genai.owasp.org/feed/", False),
    ("alignment", "Alignment Forum", "https://www.alignmentforum.org/feed.xml", False),
    ("aiid", "AI Incident Database", "https://incidentdatabase.ai/rss.xml", False),
    ("hn", "Hacker News", "https://hnrss.org/newest?q=LLM&points=100", True),
)


def rss(name, url, general):
    return lambda a: feed(name, url, rules.AI if general else None)


BLUESKY = (
    ("bsky_mollick", "Ethan Mollick（Bluesky）", "https://bsky.app/profile/emollick.bsky.social/rss"),
    ("bsky_mitchell", "Melanie Mitchell（Bluesky）", "https://bsky.app/profile/melaniemitchell.bsky.social/rss"),
    ("bsky_audreyt", "唐鳳（Bluesky）", "https://bsky.app/profile/audreyt.org/rss"),
)

YOUTUBE = (
    ("yt_hungyi", "李宏毅（YouTube）", "https://www.youtube.com/@HungyiLeeNTU/videos?hl=en&gl=US"),
    ("yt_vivian", "陳縕儂（YouTube）", "https://www.youtube.com/@VivianMiuLab/videos?hl=en&gl=US"),
)


# 名稱 -> (類別, 函式)
SOURCES = {key: ("news", rss(name, url, general)) for key, name, url, general in FEEDS}
SOURCES.update({key: ("news", lambda a, name=name, url=url: bluesky(name, url)) for key, name, url in BLUESKY})
SOURCES.update({key: ("news", lambda a, name=name, url=url: youtube(name, url)) for key, name, url in YOUTUBE})
SOURCES.update({
    "apify_x": ("social", apify_x), "osint_x": ("social", osint_x), "osint_reddit": ("social", osint_reddit),
    "ghtrending": ("news", ghtrending),
    "hfpapers": ("papers", hfpapers),
    "openai_dev": ("news", openai_dev),
    "aisi": ("news", aisi),
    "anthropic": ("news", anthropic),
    "technews": ("news", technews),
    "ithome": ("news", ithome),
    "isec": ("news", informationsecurity),
    "cna": ("news", lambda a: sitemap("中央社", "https://www.cna.com.tw/googlenewssitemap_fromremote_cfp.xml")),
})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="", help="逗號分隔的來源名稱")
    ap.add_argument("--ltn-days", type=int, default=2)
    a = ap.parse_args()
    names = [n for n in a.only.split(",") if n] or list(SOURCES)
    os.makedirs(a.out, exist_ok=True)
    status, ok = {}, 0
    for name in names:
        kind, fn = SOURCES[name]
        t0 = time.time()
        now = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        try:
            rows, parsed = fn(a)
            tmp = os.path.join(a.out, name + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(json.dumps({"kind": kind, **r}, ensure_ascii=False) + "\n" for r in rows)
            os.replace(tmp, os.path.join(a.out, name + ".jsonl"))
            status[name] = {"ok": True, "at": now, "parsed": parsed, "kept": len(rows)}
            ok += 1
        except Exception as e:  # noqa: BLE001 — 一個來源壞掉不能拖垮其他來源；錯誤寫進狀態檔
            code = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else type(e).__name__
            status[name] = {"ok": False, "at": now, "error": f"{code}: {e}"[:200]}
        s = status[name]
        if name == "apify_x" and APIFY_USAGE:
            s["usage"] = dict(APIFY_USAGE)
        s["seconds"] = round(time.time() - t0, 1)
        print(f"[{name}] " + (f"OK 解析 {s['parsed']} 保留 {s['kept']}" if s["ok"] else f"失敗 {s['error']}")
              + f"（{s['seconds']}s）", flush=True)
    with open(os.path.join(a.out, "status.json"), "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=1)
    print(f"完成 {ok}/{len(names)}")
    return 0 if ok else 1  # 全部失敗才算整次失敗


if __name__ == "__main__":
    sys.exit(main())
