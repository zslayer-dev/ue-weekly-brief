"""소스 후보 측정 — 언리얼·게임 클라이언트 개발자를 위한 기술 소식

후보마다 실제로 요청해서 글 수, 최신 글이 얼마나 전인지, 소개 글 길이를 잰다.
  python probe_sources.py           # 모든 후보
  python probe_sources.py show 이름  # 한 후보의 글 3건을 직접 읽어 보기
"""
import re
import sys
from datetime import datetime, timedelta, timezone

import feedparser
import requests

sys.stdout.reconfigure(encoding="utf-8")

UA = {"User-Agent": "Mozilla/5.0 (newsletter-agent-course)"}
KST = timezone(timedelta(hours=9))

# (이름, 종류, 주소). 종류: rss / hn(Hacker News 검색 API)
CANDIDATES = [
    ("UE 공식 뉴스",        "rss", "https://www.unrealengine.com/en-US/rss"),
    ("UE 포럼 공지",        "rss", "https://forums.unrealengine.com/c/general/announcements/.rss"),
    ("UE 포럼 최신",        "rss", "https://forums.unrealengine.com/latest.rss"),
    ("UE 유튜브",          "rss", "https://www.youtube.com/feeds/videos.xml?channel_id=UCBobmJyzsJ6Ll7UbfhI4iwQ"),
    ("Game Developer",    "rss", "https://www.gamedeveloper.com/rss.xml"),
    ("80 Level",          "rss", "https://80.lv/feed/"),
    ("r/unrealengine",    "rss", "https://www.reddit.com/r/unrealengine/.rss"),
    ("디스이즈게임",        "rss", "https://www.thisisgame.com/rss/news.xml"),
    ("게임메카",           "rss", "https://www.gamemeca.com/rss.php"),
    ("MS C++ 팀 블로그",    "rss", "https://devblogs.microsoft.com/cppblog/feed/"),
    ("JetBrains Rider",   "rss", "https://blog.jetbrains.com/dotnet/tag/rider/feed/"),
    ("UE 포럼 릴리스",      "rss", "https://forums.unrealengine.com/tag/release-notes.rss"),
    ("HN 'Unreal' 검색",   "hn",  "https://hn.algolia.com/api/v1/search_by_date?query=Unreal%20Engine&tags=story"),
]


def strip_tags(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


def intro_text(e):
    content = strip_tags(e["content"][0]["value"]) if e.get("content") else ""
    return content or strip_tags(e.get("summary", ""))


def when(e):
    t = e.get("published_parsed") or e.get("updated_parsed")
    return datetime(*t[:6], tzinfo=timezone.utc) if t else None


def fetch(kind, url):
    r = requests.get(url, headers=UA, timeout=20)
    r.raise_for_status()
    if kind == "hn":
        hits = r.json()["hits"]
        return [{"title": h.get("title") or "", "summary": h.get("story_text") or "",
                 "at": datetime.fromisoformat(h["created_at"].replace("Z", "+00:00")),
                 "link": h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}"}
                for h in hits]
    entries = feedparser.parse(r.content).entries
    return [{"title": e.get("title", ""), "summary": intro_text(e), "at": when(e), "link": e.get("link", "")}
            for e in entries]


def measure():
    now = datetime.now(timezone.utc)
    for name, kind, url in CANDIDATES:
        try:
            items = fetch(kind, url)
        except Exception as ex:
            print(f"{name:16} | 실패: {type(ex).__name__} {str(ex)[:80]}")
            continue
        dated = [it["at"] for it in items if it["at"]]
        newest = f"{(now - max(dated)).total_seconds() / 3600:.0f}시간 전" if dated else "날짜 없음"
        week = sum(d > now - timedelta(days=7) for d in dated)
        lengths = [len(it["summary"]) for it in items[:10]]
        print(f"{name:16} | 글 {len(items):3} | 최근 7일 {week:3} | 최신 {newest:9} | 소개 글 길이(10건) {lengths}")


def show(name):
    kind, url = next((k, u) for n, k, u in CANDIDATES if n == name)
    for it in fetch(kind, url)[:3]:
        print("제목:", it["title"])
        print("시각:", it["at"].astimezone(KST) if it["at"] else None)
        print("소개:", it["summary"][:300] or "(비어 있음)")
        print("링크:", it["link"])
        print()


if __name__ == "__main__":
    if sys.argv[1:2] == ["show"]:
        show(" ".join(sys.argv[2:]))
    else:
        measure()
