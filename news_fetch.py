#!/usr/bin/env python3
"""news_fetch.py — feed list -> items.json.  Zero tokens, no LLM.

This is the ONLY part that changes when content updates. The page shell
(index.html) reads items.json at runtime, so refreshing data never touches
the layout.

Usage:  python news_fetch.py [--limit N] [--out DIR]
Exit:   0 ok, 1 nothing fetched (page keeps last data)
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import rank as rank_mod
except ImportError:
    rank_mod = None

def _gn(q: str, when: str = "7d", gl: str = "TW", ceid: str = "TW:zh-Hant") -> str:
    """Google News RSS 關鍵詞聚合。

    2026-10-26 找到的補給線：中文玩具／卡牌／炒賣的單站 RSS 幾乎全死，
    但 Google News 用關鍵詞聚合全網中文新聞，實測 7 天窗口每組 5–38 條
    （黃牛炒價崩跌、寶可夢卡 6800 萬成交、RTX 5060 Ti 下殺）。
    ⚠ `when:2d` 會幾乎歸零（中文新聞量少），一定要 7d 才夠。
    """
    return (f"https://news.google.com/rss/search?q={quote(q + ' when:' + when)}"
            f"&hl=zh-TW&gl={gl}&ceid={ceid}")


# (display name, category, feed url)
# 原則：中文優先、跟阿夜手上的東西直接相關。英文工程師 changelog 一律不收。
# 2026-10-26 實測：以下 10 個來源可讀（星洲／中國報／玩具人／原價屋的 RSS 全部失效或被擋）
FEEDS = [
    ("4Gamers",      "game",     "https://www.4gamers.com.tw/rss"),
    ("巴哈 GNN",     "game",     "https://gnn.gamer.com.tw/rss.xml"),
    # 2026-11-13 加：日系遊戲新聞英文首發站。實測 200/20 條。英文條目由凜精細翻譯（不是機翻）。
    ("Gematsu",      "game",     "https://www.gematsu.com/feed"),
    ("INSIDE",       "tech",     "https://www.inside.com.tw/feed/rss"),
    ("iThome",       "tech",     "https://www.ithome.com.tw/rss"),
    ("Unwire HK",    "tech",     "https://unwire.hk/feed/"),
    ("SoyaCincau",   "local",    "https://soyacincau.com/feed/"),
    ("Lowyat",       "local",    "https://www.lowyat.net/feed/"),
    ("Hermes",       "hermes",   "https://github.com/NousResearch/hermes-agent/releases.atom"),
    ("ComfyUI",      "pipeline", "https://github.com/comfyanonymous/ComfyUI/releases.atom"),
    ("mlllm",        "image",    "https://mlllm.io/rss.xml"),
    # 2026-10-26 第二輪擴充：實測 53 個候選，這 8 個可讀（中文優先）
    ("電腦玩物",      "tech",     "https://www.playpcesor.com/feeds/posts/default"),
    ("電腦王阿達",    "tech",     "https://www.kocpc.com.tw/feed/"),
    ("愛范兒",        "tech",     "https://www.ifanr.com/feed"),
    ("科技新報",      "tech",     "https://technews.tw/feed/"),
    ("Hobby Japan",   "toy",      "https://hjweb.jp/feed/"),
    ("電撃Hobby",     "toy",      "https://hobby.dengeki.com/feed/"),
    ("Hypebeast",     "hype",     "https://hypebeast.com/zh/feed"),
    ("ToyArk",        "toy",      "https://news.toyark.com/feed"),
    # 2026-11-14 第五輪（兩路子代理實測 60+ 個源後篩選，全部 curl 驗過條數）：
    # 繁中遊戲缺口、簡中硬體價格、日文一線、卡牌行情。
    ("udn 遊戲角落",   "game",     "https://game.udn.com/game/rssfeed"),          # 186 條
    ("ETtoday 遊戲雲", "game",     "https://feeds.feedburner.com/ettoday/game"),  # 50 條，標題本來就是社群語氣
    ("超能網",        "tech",     "https://www.expreview.com/rss.php"),         # 50 條，顯卡/SSD 價格
    ("4Gamer",        "game",     "https://www.4gamer.net/rss/index.xml"),      # 101 條，日文一線
    ("トレカ日和",     "hype",     "https://torecabiyori.com/rss.xml"),           # 128 條，日文卡價行情（唯一穩定可抓）
    ("onepiece.gg",   "hype",     "https://onepiece.gg/feed"),                  # 10 條，OP TCG 一手
    # 抓不到的一律不列（2026-11-14 實測）：PSA／Beckett／Cardmarket／VideoCardz 全 Cloudflare 403；
    # 巴哈舊 feed、游民、3DM 403；Famitsu feed 停在 2024；One Piece 官方與 TCGplayer 無 RSS。
    # Google News 關鍵詞聚合（2026-10-26）：單站中文 RSS 幾乎全死，這條補得回來。
    # 標題尾端會帶「 - 來源名」，fetch 時會清掉；source 用 <source> 裡的真站名。
    ("GN·玩具",       "toy",      _gn("玩具 模型 公仔 限量")),
    ("GN·遊戲",       "game",     _gn("遊戲 發售 預購 限定版")),
    ("GN·炒賣",       "hype",     _gn("炒賣 轉賣 黃牛 限量")),
    ("GN·卡牌",       "hype",     _gn("卡牌 集換式 收藏 抽卡")),
    ("GN·降價",       "tech",     _gn("顯卡 降價 特價 折扣")),
    # 2026-10-30 第三輪：他要「AI 圈新東西、新 project、新用法」
    ("CyberQ",        "ai",       "https://cyberq.tw/feed/"),
    ("GN·AI",         "ai",       _gn("AI 模型 開源 專案 GitHub 工具")),
    # 2026-11-05 他要 arXiv、Hacker News、GitHub Trending 三源。
    # 都是英文、量大、雜訊多——抓進來先用關鍵詞在 fetch 階段砍一輪，
    # 剩下的交給 08:00／16:00 的 news-curate-feed（會寫中文一句進 notes.json）。
    ("Hacker News",     "ai",  "https://hnrss.org/best?points=150"),
    ("arXiv",           "ai",  "http://export.arxiv.org/api/query?"
                                "search_query=cat:cs.AI+OR+cat:cs.CL+OR+cat:cs.LG"
                                "&sortBy=submittedDate&sortOrder=descending&max_results=40"),
    ("GitHub Trending", "dev", "https://mshibanami.github.io/GitHubTrendingRSS/daily/all.xml"),
]

# 每個來源進 items.json 前的關鍵詞門檻（零 token）。命中標題或摘要任一才留。
# arXiv／HN 的雜訊不是「壞新聞」，是「跟他沒關係」：理論論文、SSH 漏洞、冷門語言專案。
FILTERS = {
    "Hacker News": [
        "llm", " ai", "ai ", "agent", "model", "inference", "gpu", "local", "open source",
        "open-source", "coding", "developer", "python", "cli", "terminal",
        "sqlite", "database", "context", "memory", "embedding", "quantiz",
        "llama", "qwen", "deepseek", "gemini", "claude", "gpt", "diffusion", "image gen",
        "video gen", "comfy", "llama.cpp", "vllm", "mcp", "tool use", "rag",
    ],
    "arXiv": [
        "agent", "agentic", "tool use", "tool-use", "memory", "retrieval", "rag",
        "inference", "efficient", "quantiz", "distill", "small language", "on-device",
        "long context", "multi-agent", "web agent", "computer use", "code generation",
        "diffusion", "image generation", "video generation", "reward model",
        "benchmark", "evaluation", "prompt",
    ],
    "GitHub Trending": [
        "llm", "ai", "agent", "model", "inference", "rag", "mcp", "prompt", "llama",
        "qwen", "deepseek", "diffusion", "image", "video", "comfy", "training", "lora",
        "fine-tun", "embedding", "vector", "context", "memory", "cli", "terminal",
        "automation", "workflow", "scrap", "browser", "skill", "coding",
    ],
}

CATS = [
    ("all",      "全部"),
    ("game",     "遊戲"),
    ("tech",     "科技"),
    ("ai",       "AI"),
    ("dev",      "開發"),
    ("toy",      "玩具模型"),
    ("hype",     "炒賣"),
    ("local",    "本地"),
    ("image",    "生圖"),
    ("pipeline", "Pipeline"),
    ("hermes",   "Hermes"),
]

UA = "HermesRin-news/1.0 (+local reader)"
DEFAULT_OUT = os.path.dirname(os.path.abspath(__file__))


def clean(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def parse_date(s: str):
    if not s:
        return None
    # 2026-12-04: iThome 的 pubDate 是 "2026-12-04  12:12:02"（雙空格、無時區）,
    # strptime/fromisoformat 都會 None → 整天 12 條 ts=0 沉到頁尾。先壓成單空格。
    s = " ".join(s.split()).replace("GMT", "+0000")
    for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%Y-%m-%dT%H:%M:%S%z",
                "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d"):
        try:
            d = datetime.strptime(s, fmt)
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


BAD_IMG = ("gravatar", "feedburner", "doubleclick", "facebook.com/tr", "stats.wordpress",
           "avatars.githubusercontent", "github.githubassets", "/pixel", "1x1.",
           "badge", "shields.io", "spacer", "blank.gif")


def _ok_img(u: str) -> bool:
    if not u or u.startswith("data:"):
        return False
    low = u.lower()
    return not any(b in low for b in BAD_IMG)


def pick_image(node, ns_map):
    """找這則新聞的縮圖：enclosure / media:content / media:thumbnail / 內文第一個 <img>。
    排除頭像、追蹤像素、badge 這類假圖。"""
    for enc in node.findall("enclosure"):
        u = enc.get("url")
        if (enc.get("type") or "").startswith("image") and _ok_img(u):
            return u
    for tag in ("{http://search.yahoo.com/mrss/}content", "{http://search.yahoo.com/mrss/}thumbnail"):
        for el in node.iter(tag):
            u = el.get("url")
            if _ok_img(u) and (el.get("type", "image").startswith("image") or el.get("medium") == "image"):
                return u
    for ln in node.findall("{http://www.w3.org/2005/Atom}link"):
        u = ln.get("href")
        if (ln.get("rel") or "") in ("enclosure", "image") and (ln.get("type") or "").startswith("image") and _ok_img(u):
            return u
    # 內文 HTML 裡的第一張圖
    for field in ("description", "{http://www.w3.org/2005/Atom}content",
                  "{http://www.w3.org/2005/Atom}summary"):
        raw = node.findtext(field) or ""
        for m in re.finditer(r'<img[^>]+src=["\']([^"\']+)["\']', raw):
            u = html.unescape(m.group(1))
            if _ok_img(u):
                return u
    return ""


def fetch(url: str, limit: int):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        root = ET.fromstring(r.read())

    rows = []
    for it in root.iter("item"):
        rows.append((clean(it.findtext("title") or ""),
                     (it.findtext("link") or "").strip(),
                     clean(it.findtext("description") or "")[:280],
                     parse_date(it.findtext("pubDate") or ""),
                     pick_image(it, None)))
    if not rows:
        A = "{http://www.w3.org/2005/Atom}"
        for it in root.iter(A + "entry"):
            link = ""
            for ln in it.findall(A + "link"):
                if ln.get("rel") in (None, "alternate"):
                    link = ln.get("href") or ""
                    break
            rows.append((clean(it.findtext(A + "title") or ""), link,
                         clean(it.findtext(A + "summary") or it.findtext(A + "content") or "")[:280],
                         parse_date(it.findtext(A + "updated") or it.findtext(A + "published") or ""),
                         pick_image(it, None)))
    return rows[:limit]


_NOISE = ("分享", "讚好", "個讚", "複製連結", "WhatsApp", "Facebook", "Threads",
          "Advertisement", "Photo Credit", "-->", "閱讀時間", "字體大小", "訂閱",
          "追蹤我們", "版權所有", "相關文章", "延伸閱讀", "留言", "熱門")


def _plain(s: str) -> str:
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def article_text(url: str, limit: int = 1600) -> str:
    """抓一頁的正文段落，給頁內閱讀模式用。失敗回空字串（前端退回摘要）。"""
    if "news.google.com" in url:
        return ""          # Google News 的連結是跳轉頁，抓不到正文，別浪費 12 秒
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA,
                                                  "Accept-Language": "zh-TW,zh;q=0.9"})
        raw = urllib.request.urlopen(req, timeout=12).read()
        enc = "utf-8"
        m = re.search(rb'charset=["\']?([a-zA-Z0-9_-]+)', raw[:3000])
        if m:
            enc = m.group(1).decode("ascii", "ignore")
        try:
            t = raw.decode(enc, "ignore")
        except LookupError:
            t = raw.decode("utf-8", "ignore")
        # 有內文容器就縮進去，避免抓到整頁導航
        for pat in (r"<article[^>]*>(.*?)</article>",
                    r'<div[^>]*(?:id|class)="[^"]*(?:article-content|entry-content'
                    r'|post-content|articleContent|content-body|story)[^"]*"[^>]*>(.*?)</div>\s*</div>'):
            mm = re.search(pat, t, re.S | re.I)
            if mm and len(mm.group(1)) > 800:
                t = mm.group(1)
                break
        # 正文幾乎都在 <p>：短行（導航、標籤列）與噪音行濾掉
        ps = [_plain(x) for x in re.findall(r"<p[^>]*>(.*?)</p>", t, re.S | re.I)]
        ps = [x for x in ps if len(x) >= 25 and not any(k in x for k in _NOISE)]
        if sum(len(x) for x in ps) < 200:          # <p> 太少 → 退回全文剝標籤
            ps = [x for x in re.split(r"\n{2,}", _plain(t))
                  if len(x) >= 40 and not any(k in x for k in _NOISE)]
        return "\n\n".join(ps)[:limit]
    except Exception:
        return ""


def fetch_gnews(url: str, limit: int):
    """Google News RSS：標題尾端帶「 - 來源名」，真來源在 <source> 裡。

    回傳 6-tuple（多一個 real_source），其他格式跟 fetch() 一樣。
    """
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=25) as r:
        root = ET.fromstring(r.read())
    rows = []
    for it in root.iter("item"):
        raw_title = clean(it.findtext("title") or "")
        # 「巴哈商城 10 月 18 日當週預購排行榜 ... - GNN 新聞網」→ 去掉尾端來源
        title = re.sub(r"\s+-\s+[^-]{2,34}$", "", raw_title).strip() or raw_title
        se = it.find("source")
        real = clean(se.text or "") if se is not None else ""
        rows.append((title,
                     (it.findtext("link") or "").strip(),
                     clean(it.findtext("description") or "")[:280],
                     parse_date(it.findtext("pubDate") or ""),
                     pick_image(it, None),
                     real))
    return rows[:limit]


def hn_meta(link: str) -> dict:
    """HN 的 RSS description 只有「Comments URL」——沒有分數、沒有摘要，
    篩選模型等於只看得到標題。改用 Firebase API 補齊分數與討論數。"""
    m = re.search(r"id=(\d+)", link or "")
    if not m:
        return {}
    try:
        req = urllib.request.Request(f"https://hacker-news.firebaseio.com/v0/item/{m.group(1)}.json",
                                     headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=10) as r:
            d = json.load(r)
        url = d.get("url") or ""
        host = re.sub(r"^www\.", "", url.split("/")[2]) if "://" in url else ""
        return {"score": d.get("score", 0), "comments": d.get("descendants", 0), "host": host}
    except Exception:
        return {}


_gh_tok_cache = {}


def gh_meta(full_name: str) -> dict:
    """GitHub Trending 只有 repo 名＋README 第一句，沒有星數。補一次 repo API。"""
    if not full_name or "/" not in full_name:
        return {}
    if "tok" not in _gh_tok_cache:
        tok = ""
        _env = os.path.join(os.environ.get("HERMES_HOME") or os.path.expanduser("~/.hermes"), ".env")
        for p in (_env,):
            try:
                with open(p, encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        if line.strip().startswith("GITHUB_TOKEN"):
                            tok = line.split("=", 1)[1].strip().strip('"').strip("'")
                            break
            except OSError:
                pass
            if tok:
                break
        _gh_tok_cache["tok"] = tok or os.environ.get("GITHUB_TOKEN", "")
    h = {"User-Agent": UA, "Accept": "application/vnd.github+json"}
    tok = _gh_tok_cache["tok"]
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{full_name}", headers=h)
        with urllib.request.urlopen(req, timeout=10) as r:
            d = json.load(r)
        return {"stars": d.get("stargazers_count", 0), "lang": d.get("language") or "",
                "pushed": (d.get("pushed_at") or "")[:10], "desc": (d.get("description") or "")[:160]}
    except Exception:
        return {}


def fetch_hn(limit: int = 30):
    """Hacker News 走 Firebase 官方 API，不用 hnrss（實測經常 502）。

    topstories 給 id 清單，逐條取 item：分數、討論數、原文網域。
    RSS 的 description 只有一條「Comments URL」，篩選模型等於只看得到標題。
    """
    base = "https://hacker-news.firebaseio.com/v0"
    out = []
    try:
        req = urllib.request.Request(f"{base}/topstories.json", headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            ids = json.load(r)
    except Exception:
        return out
    for i in ids[:70]:
        if len(out) >= limit:
            break
        try:
            req = urllib.request.Request(f"{base}/item/{i}.json", headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=10) as r:
                d = json.load(r)
        except Exception:
            continue
        if not d or d.get("type") != "story" or d.get("dead") or d.get("deleted"):
            continue
        score = d.get("score") or 0
        if score < 150:
            continue
        url = d.get("url") or ""
        host = re.sub(r"^www\.", "", url.split("/")[2]) if "://" in url else ""
        bits = [f"{score} 分", f"{d.get('descendants') or 0} 則討論"]
        if host:
            bits.append(host)
        ts = d.get("time")
        out.append((clean(d.get("title") or ""),
                    url or f"https://news.ycombinator.com/item?id={i}",
                    " · ".join(bits),
                    datetime.fromtimestamp(ts, tz=timezone.utc) if ts else None,
                    ""))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=12)
    ap.add_argument("--out", default=DEFAULT_OUT)
    a = ap.parse_args()

    items, failed = [], []
    for name, cat, url in FEEDS:
        is_gn = "news.google.com" in url
        try:
            lim = 40 if name in ("arXiv", "GitHub Trending", "Hacker News") else a.limit
            if name == "Hacker News":
                rows = fetch_hn(lim)
            else:
                rows = fetch_gnews(url, lim) if is_gn else fetch(url, lim)
        except Exception:
            failed.append(name)
            continue
        for row in rows:
            if is_gn:
                title, link, summary, d, img, real_src = row
            else:
                title, link, summary, d, img = row
                real_src = ""
            if not title or not link:
                continue
            # GitHub Trending 的 RSS 沒有逐條 pubDate（只有 channel 的）→ 當成「今天」
            if not d and name == "GitHub Trending":
                d = datetime.now(timezone.utc)
            # 同一則新聞的多語言版本（mlllm 有英／俄、GitHub release 有 ru/zh 翻譯頁）：只留英文
            if ("/ru/" in link or "/zh/" in link) and name in ("Hermes", "ComfyUI", "mlllm"):
                continue                        # GitHub release 的翻譯頁
            # 過濾要用「清洗前」的完整摘要判斷，否則 GitHub 只留第一句會把關鍵詞砍掉
            blob = f"{title} {summary}".lower()
            # HN：已經由 fetch_hn() 給了「分數 · 討論數 · 網域」就不再處理
            if name == "Hacker News" and not re.search(r"\d+ 分", summary):
                summary = re.sub(r"Article URL:\s*\S+", "", summary)
                summary = re.sub(r"Comments URL:\s*\S+", "", summary)
                summary = re.sub(r"(Points|Comments):\s*\d+", "", summary)
                summary = re.sub(r"^\s*Comments\s*$", "", summary).strip()
            # GitHub Trending 的 description 是整段 README，只留第一句
            if name == "GitHub Trending":
                m = re.match(r"(.{40,220}?[.。!?！？])\s", summary)
                if m:
                    summary = m.group(1)
                meta = gh_meta(title)
                if meta:
                    head = f"⭐{meta['stars']}"
                    if meta.get("lang"):
                        head += f" · {meta['lang']}"
                    if meta.get("pushed"):
                        head += f" · 最後更新 {meta['pushed']}"
                    summary = f"{head}｜{meta.get('desc') or summary}"

            words = FILTERS.get(name)
            if words:
                if not any(w in blob for w in words):
                    continue
            items.append({
                "source": real_src or name, "cat": cat, "title": title, "link": link,
                "summary": summary, "img": img,
                "ts": int(d.timestamp()) if d else 0,
                "date": d.astimezone().strftime("%m-%d %H:%M") if d else "",
            })

    if not items:
        print("nothing fetched; keeping existing items.json", file=sys.stderr)
        return 1

    # 手挑條目：curated.json（凜或他手動加的，不是 RSS）。
    # 3 天內有效，過期自動淘汰，避免手挑永遠佔著版面。
    cur_path = os.path.join(a.out, "curated.json")
    curated_kept = 0
    if os.path.exists(cur_path):
        try:
            with open(cur_path, encoding="utf-8") as f:
                cur_list = json.load(f)
        except Exception:
            cur_list = []
        now_ts = int(datetime.now(timezone.utc).timestamp())
        for c in cur_list:
            if not (c.get("title") and c.get("link")):
                continue
            ts = int(c.get("ts") or 0)
            if not ts or now_ts - ts > 3 * 86400:
                continue
            items.append({
                "source": c.get("source") or "手挑",
                "cat": c.get("cat") or "tech",
                "title": c["title"], "link": c["link"],
                "summary": c.get("summary") or "",
                "img": c.get("img") or "",
                "ts": ts, "date": c.get("date") or "",
                "curated": True,
            })
            curated_kept += 1
        if curated_kept:
            print(f"[curated] {curated_kept} 條手挑", file=sys.stderr)

    os.makedirs(a.out, exist_ok=True)
    p = os.path.join(a.out, "items.json")

    old = None
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                old = json.load(f)
        except Exception:
            old = None

    # 某個來源這次抓不到（限流／逾時）→ 沿用它上次的條目。
    # 否則資料會在「85 條 / 73 條」之間來回跳，每輪都留一個假 commit。
    if failed and old:
        have = {i["title"].lower()[:80] for i in items}
        carried = [i for i in old.get("items", [])
                   if i.get("source") in failed and i["title"].lower()[:80] not in have]
        if carried:
            items.extend(carried)
        print(f"[carry-over] {', '.join(failed)} → +{len(carried)} 條", file=sys.stderr)

    seen, uniq = set(), []
    for it in sorted(items, key=lambda x: -x["ts"]):
        k = it["title"].lower()[:80]
        if k in seen:
            continue
        seen.add(k)
        uniq.append(it)

    # 日文標題翻中文：只翻含假名的（20 條左右），整批一次呼叫，快取命中就 0 成本。
    # ⚠ 必須排在 rank() 之前：rank 回傳的是複製品，先翻再排才不會只翻到 items。
    try:
        import translate as translate_mod
        n_tr = translate_mod.translate_items(uniq, os.path.join(a.out, "translate_cache.json"))
        if n_tr:
            print(f"[translate] {n_tr} 條日文標題已翻", file=sys.stderr)
    except Exception as e:
        print(f"[translate] failed: {type(e).__name__}: {e}", file=sys.stderr)

    # 評分與每日精選（純規則，零 token）。每輪都重算——評分規則會改，即使新聞沒變。
    picks, stats = uniq[:15], {}
    if rank_mod is not None:
        try:
            ranked = rank_mod.rank(uniq, limit=15)
            picks, stats = ranked["picks"], ranked["stats"]
        except Exception as e:
            print(f"[rank] failed: {type(e).__name__}: {e}", file=sys.stderr)

    # 手挑條目優先進精選：最多佔 5 條，其餘名額留給評分演算法。
    # 不靠 score 加成，因為 cat/source 上限會把同源的手挑擠掉。
    # ⚠ 只有 24 小時內的手挑才可以霸位；按時間新到舊排。
    #   2026-11-03 實測：三條 96.6 小時前的手挑卡在精選最前面四天，
    #   資料明明每兩小時更新，他打開看到的永遠是同一批舊新聞。
    _now_ts = int(datetime.now(timezone.utc).timestamp())
    cur_picks = [x for x in uniq
                 if x.get("curated") and _now_ts - int(x.get("ts") or 0) <= 24 * 3600]
    cur_picks.sort(key=lambda x: int(x.get("ts") or 0), reverse=True)
    cur_picks = cur_picks[:5]
    if cur_picks:
        from difflib import SequenceMatcher
        cl = {x["link"] for x in cur_picks}

        def _dup_of_curated(it) -> bool:
            t = it.get("title") or ""
            return any(SequenceMatcher(None, t, c.get("title") or "").ratio() > 0.55
                       for c in cur_picks)

        picks = (cur_picks + [x for x in picks
                              if x.get("link") not in cl and not _dup_of_curated(x)])[:15]
        print(f"[curated] {len(cur_picks)} 條進精選", file=sys.stderr)

    # 頁內閱讀模式：只給精選抓正文（11 條約 3 秒）。link 沒變就吃快取，
    # 否則 cron 每 2 小時會把同樣那 11 頁重抓一次。
    cache_p = os.path.join(a.out, "article_cache.json")
    cache = {}
    if os.path.exists(cache_p):
        try:
            with open(cache_p, encoding="utf-8") as f:
                cache = json.load(f)
        except Exception:
            cache = {}
    fresh = 0
    for it in picks:
        lk = it.get("link", "")
        if lk in cache:
            it["full"] = cache[lk]
        else:
            it["full"] = article_text(lk)
            cache[lk] = it["full"]
            fresh += 1
    if fresh:
        if len(cache) > 400:                      # 快取別無限長
            keep = {x.get("link", "") for x in picks}
            cache = {k: v for k, v in cache.items() if k in keep}
        try:
            with open(cache_p, "w", encoding="utf-8") as f:
                json.dump(cache, f, ensure_ascii=False)
        except Exception:
            pass
        print(f"[reader] 新抓 {fresh} 篇正文", file=sys.stderr)

    # 內容沒變就不重寫（否則 generated_at 每次都變，git 每輪都留下一個空 commit）
    # picks 也算進「有沒有變」，因為評分規則改了就要更新。
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                old = json.load(f)
            sig = lambda ps: [(x.get("link"), x.get("zh")) for x in ps]
            if (old.get("items") == uniq
                    and sig(old.get("picks", [])) == sig(picks)
                    and all("full" in x for x in old.get("picks", []))
                    and old.get("cats") == [list(c) for c in CATS]):
                print(f"{len(uniq)} items, no change -> keep {p}")
                return 0
        except Exception:
            pass

    payload = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cats": CATS,
        "items": uniq,
        "picks": picks,
        "stats": stats,
    }
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, p)          # atomic: page never reads a half-written file

    print(f"{len(uniq)} items, {len(failed)} feed(s) failed -> {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
