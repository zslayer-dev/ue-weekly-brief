"""언리얼 개발자 주간 브리핑 — 뉴스레터 에이전트 (L03 프로젝트)

독자: 언리얼 엔진으로 일하는 게임 클라이언트 개발자
주기: 주 1회
흐름: ① 수집 → ② 선별 → ③ 요약 → ④ 검수 → ⑤ 발행 (LangGraph)

실행:  python newsletter.py [수집 일수, 기본 7] [--items 수집 목록] [--picks 선별 결과] [--drafts 요약 결과] [--preview 보낼 카드]
환경 변수: GEMINI_API_KEY 또는 OPENAI_API_KEY, DISCORD_WEBHOOK_URL, DRY_RUN(0일 때만 실제 발송),
          GITHUB_TOKEN(선택, GitHub API 한도를 늘림)
"""
import json
import operator
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Literal, TypedDict

import feedparser
import requests
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send
from pydantic import BaseModel, Field

UA = {"User-Agent": "Mozilla/5.0 (newsletter-agent-course)"}
KST = timezone(timedelta(hours=9))
SUMMARY_MAX = 1500      # 근거로 남길 소개 글 길이. 전문을 주는 피드(MS, JetBrains)와 긴 릴리스 노트를 자른다


# ══ ① 수집 ═══════════════════════════════════════════════════════════
# 직접 발표하는 곳(공식 뉴스·유튜브·MS·JetBrains·GitHub)과 취재·반응하는 곳(Game Developer·HN)을 섞는다.
# 채택·제외 이유는 REPORT.md의 소스 채택표에 있다.
RSS_SOURCES = [
    ("UE 공식 뉴스",     "https://www.unrealengine.com/en-US/rss"),
    ("UE 유튜브",       "https://www.youtube.com/feeds/videos.xml?channel_id=UCBobmJyzsJ6Ll7UbfhI4iwQ"),
    ("Game Developer", "https://www.gamedeveloper.com/rss.xml"),
    ("MS C++ 블로그",   "https://devblogs.microsoft.com/cppblog/feed/"),
    ("JetBrains Rider", "https://blog.jetbrains.com/dotnet/tag/rider/feed/"),
    # 렌더링·그래픽스 쪽 (Game Developer 업계 뉴스에 밀려 비던 도구·라이브러리·기술 사례 칸을 채우려고 추가)
    ("Graphics Programming weekly", "https://www.jendrikillner.com/index.xml"),
    ("MS DirectX 블로그", "https://devblogs.microsoft.com/directx/feed/"),
    ("AMD GPUOpen",     "https://gpuopen.com/feed/"),
    ("Khronos 뉴스",     "https://www.khronos.org/feeds/news_feed"),
]

# 게임 클라이언트 개발에서 널리 쓰는 C++ 라이브러리·도구 (GitHub 릴리스)
GITHUB_REPOS = [
    "EpicGames/PixelStreamingInfrastructure",
    "ocornut/imgui",
    "microsoft/DirectXShaderCompiler",
    "jrouwe/JoltPhysics",
    "microsoft/vcpkg",
    "NVIDIA-RTX/Streamline",
]

# Hacker News에서 언리얼·에픽 관련 화제 글 (요약이 비어 있는 경우가 많다 → ③에서 원문을 가져온다)
HN_QUERIES = ["UE5", "Unreal Engine", "Epic Games"]
HN_MIN_POINTS = 10      # 추천이 이보다 적은 글은 화제가 되지 않은 것으로 보고 뺀다


def strip_tags(s) -> str:
    """HTML 태그를 지우고 공백을 하나로 모은다. (UE 공식 뉴스는 제목에도 <p>가 들어 있다)"""
    import html
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def intro_text(entry) -> str:
    """RSS 글 한 건의 소개 글. content가 있으면 content, 없으면 summary (L02 섹션 3의 규칙)"""
    content = strip_tags(entry["content"][0]["value"]) if entry.get("content") else ""
    return content or strip_tags(entry.get("summary", ""))


def entry_time(entry):
    """발행 시각. 이 소스들은 모두 시간대를 적으므로 feedparser가 준 UTC 값을 그대로 쓴다."""
    t = entry.get("published_parsed") or entry.get("updated_parsed")
    return datetime(*t[:6], tzinfo=timezone.utc) if t else None


def item(title, url, source, at, summary, kind, **extra) -> dict:
    """모든 소스의 글을 같은 모양으로 맞춘다."""
    return {"title": strip_tags(title), "url": url, "source": source, "at": at,
            "summary": (summary or "")[:SUMMARY_MAX], "kind": kind, **extra}


def from_rss(cutoff):
    items, dead = [], []
    for name, url in RSS_SOURCES:
        try:
            r = requests.get(url, headers=UA, timeout=20)
            r.raise_for_status()
            entries = feedparser.parse(r.content).entries
        except Exception:
            dead.append(name)
            continue
        for e in entries:
            at = entry_time(e)
            if at and at >= cutoff:
                items.append(item(e.get("title", ""), e.get("link", ""), name, at, intro_text(e), "rss"))
    return items, dead


def from_github(cutoff):
    """GitHub REST API로 저장소마다 최근 릴리스를 가져온다. 키 없이 시간당 60회."""
    headers = {**UA, "Accept": "application/vnd.github+json"}
    if os.environ.get("GITHUB_TOKEN"):          # GitHub Actions가 자동으로 주는 토큰. 있으면 한도가 늘어난다
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    items = []
    for repo in GITHUB_REPOS:
        r = requests.get(f"https://api.github.com/repos/{repo}/releases", params={"per_page": 10},
                         headers=headers, timeout=20)
        r.raise_for_status()
        for rel in r.json():
            if rel.get("draft") or not rel.get("published_at"):
                continue
            at = datetime.fromisoformat(rel["published_at"].replace("Z", "+00:00"))
            if at < cutoff:
                continue
            name = repo.split("/")[1]
            items.append(item(f"{name} {rel['tag_name']} 릴리스" + (f": {rel['name']}" if rel.get("name") else ""),
                              rel["html_url"], "GitHub 릴리스", at, rel.get("body") or "", "github",
                              version=rel["tag_name"], repo=repo, prerelease=rel.get("prerelease", False)))
    return items


def from_hn(cutoff):
    """Hacker News 검색 API(Algolia). 키 없음. 요약(story_text)은 대부분 비어 있다."""
    items = []
    for q in HN_QUERIES:
        r = requests.get("https://hn.algolia.com/api/v1/search_by_date", timeout=20,
                         params={"query": q, "tags": "story",
                                 "numericFilters": f"created_at_i>{int(cutoff.timestamp())},points>={HN_MIN_POINTS}"})
        r.raise_for_status()
        for h in r.json()["hits"]:
            hn_url = f"https://news.ycombinator.com/item?id={h['objectID']}"
            items.append(item(h.get("title") or "", h.get("url") or hn_url, "Hacker News",
                              datetime.fromisoformat(h["created_at"].replace("Z", "+00:00")),
                              strip_tags(h.get("story_text")), "hn", points=h.get("points", 0), discussion=hn_url))
    return items


API_SOURCES = [("GitHub 릴리스", from_github), ("Hacker News", from_hn)]


def link_key(url: str) -> str:
    """같은 글인지 비교할 주소. 추적용 utm_ 꼬리표와 끝의 / 만 뗀다."""
    return re.sub(r"utm_\w+=[^&]*&?", "", url).rstrip("?&/")


def drop_duplicates(items: list) -> list:
    first = {}
    for it in items:
        first.setdefault(link_key(it["url"]), it)
    return list(first.values())


# ══ LLM 준비 ═════════════════════════════════════════════════════════
# Gemini의 OpenAI 호환 주소를 쓴다. openai 라이브러리는 그대로, 주소와 키만 바꾼다.
# GEMINI_API_KEY가 없고 OPENAI_API_KEY만 있으면 OpenAI로 돈다.
if os.environ.get("GEMINI_API_KEY"):
    PROVIDER, MODEL = "gemini", "gemini-3.5-flash-lite"
    EXTRA = {"reasoning_effort": "minimal"}     # Gemini 3 이후는 생각을 끌 수 없다. 가장 낮은 단계
else:
    PROVIDER, MODEL = "openai", "gpt-4.1-mini"
    EXTRA = {}

_client = None


def llm():
    """클라이언트를 처음 쓸 때 만든다. 그래서 수집만 돌릴 때는 키가 없어도 된다."""
    global _client
    if _client is None:
        from openai import OpenAI
        if PROVIDER == "gemini":
            _client = OpenAI(api_key=os.environ["GEMINI_API_KEY"],
                             base_url="https://generativelanguage.googleapis.com/v1beta/openai/", timeout=60)
        elif os.environ.get("OPENAI_API_KEY"):
            _client = OpenAI(timeout=60)
        else:
            raise RuntimeError("GEMINI_API_KEY 또는 OPENAI_API_KEY 환경 변수가 없습니다.")
    return _client


def ask(system: str, user: str, schema):
    """구조화된 답 하나를 받는다. 형식에 맞지 않으면 예외가 난다."""
    out = llm().chat.completions.parse(
        model=MODEL, temperature=0, response_format=schema, **EXTRA,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
    parsed = out.choices[0].message.parsed
    if parsed is None:
        raise RuntimeError("LLM 답을 형식에 맞게 읽지 못함")
    return parsed


# ══ ② 선별 — 1차 라벨(한 건씩 판단) → 2차 비교(서로 견줘 순위) ══════
# 이 문장이 선별 기준이다. REPORT.md에도 같은 문장을 쓴다.
CRITERIA = (
    "독자: 언리얼 엔진(C++)으로 일하는 게임 클라이언트 개발자.\n"
    "고를 것: 독자가 이번 주에 직접 검토하거나, 업데이트하거나, 작업 방식을 바꿀 이유가 생기는 소식.\n"
    "- 우선: 엔진·도구·라이브러리의 새 버전과 변경점, 성능·빌드·디버깅에 영향을 주는 변화, "
    "플랫폼·스토어 규정 변화, 구현 방법을 구체적으로 다룬 기술 사례\n"
    "- 제외: 투자·인수·인사·노조·실적 같은 회사 소식, 게임 출시·판매 소식, 행사 일정·발표 모집, "
    "아트 전용 내용, 포트나이트 제작(UEFN·Verse) 전용 내용"
)
CATEGORIES = ("엔진", "도구", "라이브러리", "플랫폼·정책", "기술 사례", "관심 밖")
LABEL_BATCH = 40    # 라벨을 한 번에 매길 후보 수. 주 30~80건 → 1~2회 호출
MIN_SCORE = 2       # 관련도가 이보다 낮으면 1차에서 탈락
PICK_MIN, PICK_MAX = 3, 5


class Label(BaseModel):
    """후보 한 건의 1차 판정. 다른 후보와 비교하지 않고 이 글만 보고 매긴다."""
    index: int = Field(description="후보 번호")
    category: Literal[CATEGORIES] = Field(description="글의 분류. 독자 업무와 관계없으면 '관심 밖'")
    score: int = Field(ge=0, le=3, description="독자 업무와의 관련도. 0 무관, 1 약함, 2 참고할 만함, 3 이번 주에 바로 확인할 일")
    reason: str = Field(description="그렇게 판단한 이유를 한국어 한 문장으로")


class Labels(BaseModel):
    labels: list[Label]


class Pick(BaseModel):
    index: int = Field(description="후보 번호")
    event: str = Field(description="이 글이 다루는 사건의 짧은 이름. 같은 사건을 다룬 글이면 같은 이름")
    reason: str = Field(description="다른 후보보다 앞선 이유를 한국어 한 문장으로")


class Drop(BaseModel):
    index: int = Field(description="후보 번호")
    reason: str = Field(description="고르지 않은 이유를 한국어 한 문장으로 (예: 다른 후보와 같은 사건, 영향이 더 작음)")


class Comparison(BaseModel):
    picks: list[Pick] = Field(description="고른 후보. 중요한 순서대로")
    dropped: list[Drop] = Field(description="고르지 않은 나머지 후보 전부")


def candidate_line(i: int, it: dict, body_chars: int) -> str:
    """LLM에 보여 줄 후보 한 줄. 제목만으로는 판단이 안 되는 글(유튜브, 릴리스)이 있어 소개 글 앞부분을 붙인다."""
    tags = []
    if it["kind"] == "github":
        tags.append("프리릴리스" if it.get("prerelease") else "정식 릴리스")
    if it["kind"] == "hn":
        tags.append(f"추천 {it.get('points', 0)}")
    head = f"{i}. [{it['source']}{' · ' + ', '.join(tags) if tags else ''}] {it['title']}"
    body = it["summary"][:body_chars]
    return head + (f"\n   {body}" if body else "")


def label_batch(items: list, idx: list) -> dict:
    """후보 번호 목록 idx에 라벨을 한 번 매긴다. 반환: {후보 번호: Label} (LLM이 빠뜨린 번호는 없음)."""
    listing = "\n".join(candidate_line(i, items[i], 300) for i in idx)
    out = ask(f"{CRITERIA}\n\n아래 후보마다 따로 분류와 관련도를 매기세요. 다른 후보와 비교하지 말고 "
              "그 글만 보고 판단합니다. 모든 번호에 하나씩 답하세요.", listing, Labels)
    return {lb.index: lb for lb in out.labels if lb.index in idx}


def label_all(items: list) -> tuple[dict, int]:
    """1차 라벨. 반환: ({후보 번호: Label}, 다시 물어 채운 수).
    LLM은 긴 목록에서 가끔 몇 건을 빠뜨린다(특히 끝쪽). 빠진 번호만 모아 한 번 더 묻고,
    그래도 빠지면 없는 채로 둔다(호출한 쪽이 '답에서 빠짐'으로 처리)."""
    found = {}
    for start in range(0, len(items), LABEL_BATCH):
        found.update(label_batch(items, list(range(start, min(start + LABEL_BATCH, len(items))))))
    missing = [i for i in range(len(items)) if i not in found]
    if not missing:
        return found, 0
    try:
        refilled = label_batch(items, missing)
    except Exception:
        refilled = {}   # 다시 묻기가 실패해도 첫 답으로 계속 간다
    found.update(refilled)
    return found, len(refilled)


def compare(items: list, idx: list) -> Comparison:
    """2차 비교. 1차를 통과한 후보를 한 번에 보여 주고 PICK_MIN~PICK_MAX건을 고르게 한다."""
    listing = "\n".join(candidate_line(i, items[i], 500) for i in idx)
    lo = min(PICK_MIN, len(idx))
    return ask(f"{CRITERIA}\n\n아래 후보를 서로 비교해 독자에게 중요한 순서대로 {lo}~{PICK_MAX}건을 고르세요. "
               "같은 사건(같은 발표의 블로그 글과 영상 등)은 하나만 고르세요. 다만 같은 발표에 딸린 소식이라도 "
               "독자가 따로 확인하거나 대응해야 하면(예: 라이선스·규정 변경) 별개의 사건으로 봅니다. "
               "고르지 않은 후보는 모두 dropped에 이유와 함께 넣으세요. "
               "이유에는 후보 번호 대신 관련 글의 제목이나 사건 이름을 쓰세요.", listing, Comparison)


STOPWORDS = {"the", "and", "for", "with", "from", "into", "now", "new", "how", "your", "you", "are", "using"}


def title_words(title: str) -> set:
    """제목의 의미 있는 낱말 (세 글자 이상이거나 숫자가 든 것). 같은 사건인지 대충 가늠할 때 쓴다."""
    words = re.findall(r"[\w.]+", title.lower())
    return {w.strip(".") for w in words if (len(w) >= 3 or any(c.isdigit() for c in w)) and w not in STOPWORDS}


def same_event_by_title(a: str, b: str) -> bool:
    """2차 비교가 실패했을 때만 쓰는 거친 대체 규칙: 의미 있는 낱말이 3개 이상 겹치면 같은 사건으로 본다.
    (예: 'Unreal Engine 5.9 Released' 와 'Unreal Engine 5.9 is now available')"""
    return len(title_words(a) & title_words(b)) >= 3


def brief_of(it: dict) -> dict:
    """기록 파일에 남길 후보 정보 (근거 글 본문은 빼고 식별 정보만)"""
    return {"title": it["title"], "source": it["source"], "url": it["url"], "at": it["at"].isoformat()}


RUNS_DIR = Path(__file__).parent / "runs"
SENT_PATH = Path(__file__).parent / "state" / "sent.json"     # 이미 보낸 글 {주소 키: 보낸 날짜}
ARCHIVE_DIR = Path(__file__).parent / "archive"               # 보낸 브리핑을 주마다 마크다운으로 남긴다
SENT_KEEP_DAYS = 90     # 이보다 오래된 기록은 지운다 (수집 기간이 7일이라 충분히 길다)


def load_sent() -> dict:
    return json.loads(SENT_PATH.read_text(encoding="utf-8")) if SENT_PATH.exists() else {}


def remember_sent(urls: list, when: datetime) -> None:
    """실제로 보낸 글의 주소를 기록한다. 다시 실행하거나 수집 기간이 겹쳐도 같은 글을 또 보내지 않으려고."""
    sent = load_sent()
    sent.update({link_key(u): f"{when:%Y-%m-%d}" for u in urls})
    old = f"{when - timedelta(days=SENT_KEEP_DAYS):%Y-%m-%d}"
    sent = {k: v for k, v in sorted(sent.items()) if v >= old}
    SENT_PATH.parent.mkdir(exist_ok=True)
    SENT_PATH.write_text(json.dumps(sent, ensure_ascii=False, indent=1), encoding="utf-8")


def escape_tilde(text: str) -> str:
    """GitHub 마크다운은 한 문단에 ~가 두 번 나오면 그 사이를 취소선으로 만든다 (예: 0~3점 … 3~5건)."""
    return re.sub(r"(?<![~\\])~(?!~)", r"\\~", text)


def archive_markdown(messages: list, skip_urls: str = "", extra_at: str = "") -> str:
    """Discord로 보낸 카드를 그대로 마크다운 한 장으로 옮긴다.
    extra_at을 주면 같은 주 페이지 뒤에 붙일 '추가 발송' 절로 만들고, skip_urls(이미 있는 페이지 내용)에 나온 글은 뺀다."""
    embeds = [e for m in messages for e in m["embeds"]]
    head, items = embeds[0], [e for e in embeds[1:] if not (skip_urls and e.get("url") and f"]({e['url']})" in skip_urls)]
    if extra_at and not items:
        return ""
    title = f"## 추가 발송 · {extra_at}" if extra_at else f"# {head['title'].lstrip('🎮 ').strip()}"
    lines = [title, "", escape_tilde(head["description"]).replace("\n", "  \n"), ""]
    for e in items:
        body = re.sub(r"(?<!\n)\n(?!\n)", "  \n", escape_tilde(e["description"]))
        lines += [f"### [{escape_tilde(e['title'])}]({e['url']})", "", body, "",
                  f"<sub>{e.get('footer', {}).get('text', '')}</sub>", ""]
    return "\n".join(lines)


def write_archive(messages: list, when: datetime) -> Path:
    """archive/YYYY-Www.md 를 쓰고, 목록(archive/README.md)을 다시 만든다.
    같은 주에 또 보냈으면(손으로 다시 돌린 경우) 덮어쓰지 않고 뒤에 '추가 발송' 절로 붙인다."""
    ARCHIVE_DIR.mkdir(exist_ok=True)
    y, w, _ = when.isocalendar()
    path = ARCHIVE_DIR / f"{y}-W{w:02d}.md"
    if path.exists():
        old = path.read_text(encoding="utf-8")
        extra = archive_markdown(messages, skip_urls=old, extra_at=f"{when:%Y-%m-%d %H:%M}")
        if extra:
            path.write_text(old.rstrip("\n") + "\n\n---\n\n" + extra, encoding="utf-8")
    else:
        path.write_text(archive_markdown(messages), encoding="utf-8")
    rows = []
    for f in sorted(ARCHIVE_DIR.glob("*-W*.md"), reverse=True):
        text = f.read_text(encoding="utf-8")
        date = re.search(r"\d{4}-\d{2}-\d{2}", text.splitlines()[0])
        rows.append(f"- [{f.stem}]({f.name}) · {date[0] if date else ''} · {text.count(chr(10) + '### ')}건")
    (ARCHIVE_DIR / "README.md").write_text("# 지난 브리핑\n\n" + "\n".join(rows) + "\n", encoding="utf-8")
    return path


def save_record(section: str, data) -> Path:
    """실행 기록 파일(runs/YYYY-MM-DD.json)에 한 단계의 기록을 덧붙인다. 같은 날 다시 돌리면 그 단계를 덮어쓴다."""
    RUNS_DIR.mkdir(exist_ok=True)
    path = RUNS_DIR / f"{datetime.now(KST):%Y-%m-%d}.json"
    record = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    record[section] = data
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return path


# ══ ③ 요약 — 근거 만들기(필요하면 원문) → 6칸 요약 → 한국어 확인 ═══════
SHORT_INTRO = 150       # 받은 소개 글이 이보다 짧으면 원문을 가져와 근거에 더한다 (HN은 항상)
MIN_EVIDENCE = 80       # 근거(제목 제외)가 이보다 짧으면 요약하지 않고 사유를 남긴다
BODY_MAX = 3000         # 원문에서 뽑아 근거에 더할 최대 길이
# AI 수집기 이름. robots.txt가 이 중 하나라도 막아 두었으면 "AI 이용을 원하지 않는 사이트"로 보고 원문을 가져오지 않는다.
# 우리 에이전트는 원문을 LLM에 넣으므로, 일반 수집기(*) 규칙뿐 아니라 사이트의 AI 거부 의사도 따른다.
RESPECT_AI_OPTOUT = True
AI_AGENTS = ("GPTBot", "ChatGPT-User", "ClaudeBot", "anthropic-ai", "Google-Extended", "CCBot", "PerplexityBot")
_robots_cache = {}


def robots_verdict(url: str) -> tuple[bool, str]:
    """원문을 가져와도 되는지와 그 이유. robots.txt를 사이트마다 한 번만 읽는다."""
    from urllib.parse import urlsplit
    from urllib.robotparser import RobotFileParser
    parts = urlsplit(url)
    site = f"{parts.scheme}://{parts.netloc}"
    if site not in _robots_cache:
        try:
            r = requests.get(site + "/robots.txt", headers=UA, timeout=20)
        except Exception:
            _robots_cache[site] = None                  # 읽지 못하면 허락을 확인할 수 없으므로 가져오지 않는다
        else:
            if r.status_code == 404:
                _robots_cache[site] = "open"            # robots.txt가 없으면 제한이 없는 것
            elif r.status_code != 200:
                _robots_cache[site] = None              # 403 등 (예: Cloudflare 확인 페이지) → 확인 불가
            else:
                rp = RobotFileParser()
                rp.parse(r.text.splitlines())
                _robots_cache[site] = rp
    rp = _robots_cache[site]
    if rp is None:
        return False, "robots.txt를 확인할 수 없음"
    if rp == "open":
        return True, "robots.txt 없음"
    if not rp.can_fetch("*", url):
        return False, "robots.txt가 수집을 금지"
    if RESPECT_AI_OPTOUT:
        blocked = [a for a in AI_AGENTS if not rp.can_fetch(a, url)]
        if blocked:
            return False, f"robots.txt가 AI 수집기를 차단 ({', '.join(blocked[:3])} 등)"
    return True, "robots.txt 허용"


def extract_body(html_text: str) -> str:
    """HTML에서 본문 문단(<p>)만 뽑는다. <article>이 있으면 그 안의 문단만 쓴다.
    trafilatura 같은 전용 라이브러리보다 거칠지만, 요약의 '근거'로 쓰기에는 충분하고 의존성이 늘지 않는다."""
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.depth = {"article": 0, "p": 0, "skip": 0}
            self.all, self.in_article, self.buf = [], [], []

        def handle_starttag(self, tag, attrs):
            if tag in ("script", "style", "nav", "footer", "aside", "form"):
                self.depth["skip"] += 1
            elif tag == "article":
                self.depth["article"] += 1
            elif tag == "p":
                self.depth["p"] += 1
                self.buf = []

        def handle_endtag(self, tag):
            if tag in ("script", "style", "nav", "footer", "aside", "form"):
                self.depth["skip"] = max(0, self.depth["skip"] - 1)
            elif tag == "article":
                self.depth["article"] = max(0, self.depth["article"] - 1)
            elif tag == "p" and self.depth["p"]:
                self.depth["p"] -= 1
                text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
                if len(text) >= 40 and not self.depth["skip"]:     # 짧은 문단은 버튼·캡션일 가능성이 높다
                    self.all.append(text)
                    if self.depth["article"]:
                        self.in_article.append(text)

        def handle_data(self, data):
            if self.depth["p"]:
                self.buf.append(data)

    p = P()
    p.feed(html_text)
    paras = p.in_article or p.all
    return " ".join(paras)[:BODY_MAX]


def build_evidence(it: dict) -> dict:
    """근거 글을 만든다. 제목 + 받은 소개 글이 기본이고, 짧으면 원문 본문을 더한다(R-3~R-5)."""
    intro = it["summary"]
    body, note = "", "받은 소개 글만 사용"
    # HN 자체 글(Ask HN 등)은 본문이 이미 intro에 있고 주소가 HN 토론 페이지라 가져올 원문이 없다
    hn_self = it["kind"] == "hn" and it["url"] == it.get("discussion")
    if not hn_self and (it["kind"] == "hn" or len(intro) < SHORT_INTRO):
        ok, why = robots_verdict(it["url"])
        if not ok:
            note = f"원문 안 가져옴: {why}"
        else:
            try:
                r = requests.get(it["url"], headers=UA, timeout=20)
                r.raise_for_status()
                body = extract_body(r.text)
                note = f"원문 {len(body)}자 추가 ({why})" if body else "원문 본문 추출 실패"
            except Exception as e:
                note = f"원문 가져오기 실패 ({type(e).__name__})"
    # 출처·날짜도 근거에 넣는다. 요약이 날짜를 쓰면 검수(M4)가 근거 안에서 찾을 수 있어야 하므로
    parts = [f"출처: {it['source']} · 발행일 {it['at'].astimezone(KST):%Y-%m-%d}", f"제목: {it['title']}"]
    if intro:
        parts.append(f"소개 글: {intro}")
    if body:
        parts.append(f"원문 발췌: {body}")
    return {"text": "\n".join(parts), "length": len(intro) + len(body), "note": note}


class Draft(BaseModel):
    """소식 한 건의 요약. headline·summary·facts는 근거를 옮기는 칸, impact·action은 해석 칸 → 검수 기준이 다르다"""
    headline: str = Field(description="한국어 제목, 40자 이내. 제품·기능 이름은 원문 표기 그대로")
    summary: str = Field(description="무엇이 바뀌었나. 근거에 있는 내용만 한국어 1~2문장, ~합니다체")
    impact: str = Field(description="언리얼 C++ 클라이언트 개발자에게 어떤 의미인지 한국어 1문장. 새로운 사실은 넣지 않는다")
    # 예시를 '릴리스 노트에서 확인'으로 두었더니 릴리스 노트가 없는 글에도 그대로 따라 썼다 (칸 설명도 프롬프트다)
    action: str = Field(description="독자가 이번 주에 해 볼 일 한국어 1문장. 확인할 대상은 원문 링크나 근거에 나온 것"
                                    "(기능·버전·보고서 이름)으로 한정한다. 예: '원문에서 X 기능의 지원 플랫폼 확인'")
    facts: list[str] = Field(description="요약에 쓴 버전 번호·날짜·숫자를 근거에 적힌 표기 그대로. 없으면 빈 목록")
    evidence: list[str] = Field(description="요약의 근거가 된 근거 글 속 문장을 원문 그대로 1~3개 (번역하지 않는다)")


WRITER = ("당신은 언리얼 엔진으로 일하는 게임 클라이언트 개발자를 위한 주간 기술 브리핑 기자입니다.\n"
          "주어진 근거 글만 사용해 소식 한 건을 한국어로 요약합니다. 근거에 없는 버전·날짜·숫자·기능을 만들지 마세요.\n"
          "제품·기능·회사 이름은 원문 표기(영어)를 그대로 써도 되지만 문장은 한국어로 씁니다.\n"
          "숫자는 근거의 표기 그대로 씁니다(5 million을 500만으로 바꾸는 식의 단위 환산 금지). "
          "근거가 추측·예정으로 말한 것(appears to, expected, plans)은 요약에서도 추측·예정으로 씁니다. "
          "action은 근거에 나오지 않는 문서(공식 문서, 릴리스 노트, 가이드 등)를 가리키지 않습니다.")


def korean_ratio(text: str) -> float:
    """한글 비율. 대문자로 시작하거나 숫자가 든 영어 낱말(Unreal, UE5, ImGui 같은 고유명사)은 세지 않는다.
    소문자로 시작하는 영어 낱말이 많으면(= 영어 문장) 비율이 떨어진다."""
    hangul = len(re.findall(r"[가-힣]", text))
    english = sum(len(w) for w in re.findall(r"\b[a-z][a-zA-Z]*\b", text))
    return hangul / (hangul + english) if hangul + english else 0.0


KOREAN_MIN = 0.6


def write_draft(it: dict, evidence: str, extra: str = "") -> Draft:
    return ask(WRITER, evidence + (f"\n\n{extra}" if extra else ""), Draft)


def draft_text(d: dict) -> str:
    return " ".join([d["headline"], d["summary"], d["impact"], d["action"]])


# ══ ④ 검수 — 코드 검사(숫자·근거 문장) + LLM 검사(내용), 불합격이면 1회 다시 쓰기 ═══
def numbers_in(text: str) -> set:
    """글 속 숫자 덩어리. 5.9 / 1.10.2611 / 2026-12-18(→ 2026, 12, 18) / 1,200(→ 1200)"""
    return {n.replace(",", "") for n in re.findall(r"\d+(?:[.,]\d+)*", text)}


def squash(s: str) -> str:
    """근거 문장 대조용: 따옴표 종류·공백·대소문자·마크다운 기호 차이를 없앤다.
    (GitHub 릴리스 노트는 마크다운이라 '**Shader Model 6.10**'을 LLM이 'Shader Model 6.10'으로 인용한다)"""
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)        # [글자](주소) → 글자
    s = re.sub(r"[*`#>]+", "", s)
    s = s.lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"[\s\"']+", " ", s).strip(" .")


def stray_letters(text: str, evidence: str = "") -> str:
    """한글·라틴(영어, é 같은 악센트 포함)·그리스 문자가 아닌 글자. 근거 글에 원래 있던 글자는 뺀다.
    LLM이 가끔 낱말 중간에 다른 언어 문자를 섞는다(예: '하드웨어 가속 मैट릭스'). 한글 비율 검사는
    한글과 영어만 세므로 이런 글자를 보지 못한다."""
    def ok(ch):
        o = ord(ch)
        return (not ch.isalpha() or o < 0x250 or 0x370 <= o < 0x400 or 0x1E00 <= o < 0x1F00
                or 0xAC00 <= o <= 0xD7A3 or 0x1100 <= o < 0x1200 or 0x3130 <= o < 0x3190)
    return "".join(dict.fromkeys(ch for ch in text if not ok(ch) and ch not in evidence))


def code_check(d: dict, evidence: str) -> list:
    """V-1: 요약에 나온 숫자가 근거에 그대로 있는지, 근거 문장이 근거 글에 실제로 있는지 코드로 대조한다.
    요약에 한국어·영어가 아닌 엉뚱한 문자가 섞였는지도 본다."""
    problems = []
    stray = stray_letters(draft_text(d) + " " + " ".join(d["facts"]), evidence)
    if stray:
        problems.append(f"[코드] 한국어·영어가 아닌 문자가 섞임: '{stray[:10]}' — 그 낱말을 한국어나 영어로 고칠 것")
    have = numbers_in(evidence)
    # 버전 번호의 앞부분도 인정한다: 근거에 5.9가 있으면 'UE5'의 5, 1.10.2611이 있으면 1.10
    have |= {".".join(n.split(".")[:k]) for n in have for k in range(1, n.count(".") + 1)}
    for n in sorted(numbers_in(draft_text(d) + " " + " ".join(d["facts"])) - have):
        problems.append(f"[코드] 숫자 '{n}'이(가) 근거에 없음")
    ev = squash(evidence)
    for q in d["evidence"]:
        if squash(q) not in ev:
            problems.append(f"[코드] 근거 문장이 근거 글에 그대로 없음: \"{q[:60]}\"")
    return problems


class Verdict(BaseModel):
    problems: list[str] = Field(description="발견한 문제. 칸 이름을 앞에 붙인다 (예: 'summary: 근거는 예정이라 했는데 확정처럼 씀'). 문제가 없으면 빈 목록")
    passed: bool = Field(description="문제가 하나도 없으면 true")


CHECKER = ("당신은 기술 뉴스레터의 사실 검수자입니다. [근거 글]과 [요약]을 대조합니다.\n"
           "- headline, summary, facts: 근거 글에 있는 내용만 허용. 근거에 없는 기능·수치·날짜, "
           "근거의 추측·예정(appears to, expected, plans)을 확정처럼 쓴 것, 범위를 부풀린 것은 문제입니다.\n"
           "- impact, action: 독자에게 주는 의미와 할 일이라 해석은 허용합니다. 그러나 근거에 없는 새 사실"
           "(존재하지 않는 문서·기능·수치, 근거보다 큰 효과 주장)을 사실처럼 쓰면 문제입니다. "
           "action이 근거에 언급되지 않은 문서(공식 문서, 릴리스 노트, 가이드 등)를 확인하라고 하는 것도 문제입니다. "
           "원문 자체나 근거에 나온 대상을 확인하라는 것은 괜찮습니다. "
           "독자(언리얼 엔진으로 일하는 C++ 게임 클라이언트 개발자)의 작업 맥락을 언급하는 것"
           "(예: '언리얼 프로젝트에서 쓰고 있다면')은 새 사실이 아니므로 문제가 아닙니다.\n"
           "- 번역·말 바꿈·요약으로 생긴 표현 차이는 뜻이 같으면 문제가 아닙니다.\n"
           "사소한 문체는 보지 말고 사실 관계만 판정하세요.")


def llm_check(d: dict, evidence: str) -> list:
    """V-2, V-3: 요약을 쓴 호출과 별개의 호출로 내용을 대조한다."""
    shown = {k: d[k] for k in ("headline", "summary", "impact", "action", "facts")}
    v = ask(CHECKER, f"[근거 글]\n{evidence}\n\n[요약]\n{json.dumps(shown, ensure_ascii=False, indent=1)}", Verdict)
    return [] if v.passed and not v.problems else [f"[LLM] {p}" for p in v.problems] or ["[LLM] 불합격 (이유 없음)"]


def inspect(d: dict, evidence: str) -> list:
    """코드 검사와 LLM 검사를 모두 돌려 문제를 모은다. 다시 쓸 때 두 쪽 지적을 한꺼번에 알려 주려고 둘 다 돈다."""
    problems = code_check(d, evidence)
    try:
        problems += llm_check(d, evidence)
    except Exception as e:
        try:
            problems += llm_check(d, evidence)      # 서버 오류는 한 번 더 시도
        except Exception:
            problems.append(f"[LLM] 검사 호출 실패 ({type(e).__name__}) — 검수하지 못한 요약은 내보내지 않는다")
    return problems


def verify_one(entry: dict) -> tuple[dict, str]:
    """소식 한 건 검수. 불합격이면 문제점을 알려 주고 한 번만 다시 쓰게 한 뒤 다시 검사한다(V-4)."""
    ev, d = entry["evidence_text"], entry["draft"]
    short = entry["title"][:40]
    first = inspect(d, ev)
    if not first:
        return {**entry, "verdict": "pass", "problems": []}, f"④ 검수   ✔ 합격 — {short}"
    feedback = ("[직전 요약]\n" + json.dumps(d, ensure_ascii=False) + "\n\n[검수에서 지적된 문제]\n- " + "\n- ".join(first)
                + "\n\n위 문제를 고쳐 다시 쓰세요. 근거에 없는 내용은 빼고, 숫자는 근거 표기 그대로 씁니다.")
    try:
        d2 = write_draft(entry, ev, feedback).model_dump()
    except Exception as e:
        return ({**entry, "verdict": "drop", "problems": first, "rewrite_error": type(e).__name__},
                f"④ 검수   ✘ 탈락 (다시 쓰기 실패) — {short}")
    second = inspect(d2, ev)
    if korean_ratio(draft_text(d2)) < KOREAN_MIN:
        second.append("[코드] 다시 쓴 요약의 한글 비율 미달")
    if not second:
        return ({**entry, "draft": d2, "first_draft": d, "verdict": "pass_after_rewrite", "problems": first},
                f"④ 검수   ✔ 다시 쓴 뒤 합격 — {short} (처음 문제 {len(first)}개: {first[0][:50]})")
    return ({**entry, "first_draft": d, "rewritten": d2, "verdict": "drop", "problems": first, "problems_after": second},
            f"④ 검수   ✘ 탈락 — {short} (다시 써도 문제 {len(second)}개: {second[0][:50]})")


# ══ State ════════════════════════════════════════════════════════════
class Brief(TypedDict):
    days: int                                   # 최근 며칠의 소식을 모을지 (주 1회 발송 → 7)
    collected: list                             # ① 수집한 소식
    picked: list                                # ② 고른 소식
    rejected: list                              # ② 탈락한 소식과 이유 (선별 근거 기록)
    drafted: Annotated[list, operator.add]      # ③ 요약 (여러 워커가 동시에 쓴다)
    verified: list                              # ④ 검수를 통과한 요약
    published: bool                             # ⑤ Discord가 저장을 확인했는지
    halted: str                                 # 중간 단계가 통째로 실패한 이유. 있으면 발행하지 않는다
    log: Annotated[list, operator.add]


# ══ 노드 ═════════════════════════════════════════════════════════════
def collect(s: dict) -> dict:
    cutoff = datetime.now(timezone.utc) - timedelta(days=s["days"])
    items, dead = from_rss(cutoff)
    for name, fetch in API_SOURCES:
        try:
            items += fetch(cutoff)
        except Exception:
            dead.append(name)                   # 한 곳이 실패해도 멈추지 않되 이름은 남긴다
    items = drop_duplicates(items)
    sent = load_sent()
    already = [it for it in items if link_key(it["url"]) in sent]
    items = [it for it in items if link_key(it["url"]) not in sent]
    # 0건인 소스도 보이게 센다. 빈 주가 정상인 소스(MS·JetBrains·GitHub)와 죽은 소스를 구분하려고
    counts = Counter({name: 0 for name, _ in RSS_SOURCES + API_SOURCES if name not in dead})
    counts.update(it["source"] for it in items)
    by_source = " · ".join(f"{k} {v}" for k, v in counts.most_common())
    line = f"① 수집   최근 {s['days']}일 · {len(items)}건 ({by_source})"
    line += f" · 이미 보낸 글 {len(already)}건 제외" if already else ""
    return {"collected": items, "log": [line + (f" · 응답 없음 {dead}" if dead else "")]}


def select(s: dict) -> dict:
    items = s["collected"]
    if not items:                                       # S-6: 후보가 없으면 LLM을 부르지 않는다
        save_record("select", {"criteria": CRITERIA, "picked": [], "rejected": []})
        return {"picked": [], "rejected": [], "log": ["② 선별   후보 0건 → 건너뜀"]}

    rejected = []

    def reject(i, stage, reason, label=None):
        rejected.append({**brief_of(items[i]), "stage": stage, "reason": reason,
                         **({"category": label.category, "score": label.score} if label else {})})

    # ── 1차: 한 건씩 라벨 ──
    try:
        labels, refilled = label_all(items)
    except Exception as e:
        # 라벨이 통째로 실패하면 고를 근거가 없다. 억지로 고르지 않고 이유를 남긴 채 다음 단계로 간다
        for i in range(len(items)):
            reject(i, "1차 라벨", "LLM 호출 실패")
        save_record("select", {"criteria": CRITERIA, "error": f"{type(e).__name__}: {e}",
                               "picked": [], "rejected": rejected})
        # '소식 없음'과 'LLM 실패'는 다르다. 실패를 소식 없음 카드로 보내지 않도록 표시해 둔다
        return {"picked": [], "rejected": rejected, "halted": f"선별 단계 LLM 호출 실패 ({type(e).__name__})",
                "log": [f"② 선별   1차 라벨 실패 ({type(e).__name__}) → 0건"]}

    passed = []
    for i in range(len(items)):
        lb = labels.get(i)
        if lb is None:
            reject(i, "1차 라벨", "LLM 답에서 빠짐")
        elif lb.category == "관심 밖" or lb.score < MIN_SCORE:
            reject(i, "1차 라벨", lb.reason, lb)
        else:
            passed.append(i)

    # ── 2차: 통과한 후보끼리 비교 ──
    picks, compare_note = [], ""
    if len(passed) == 1:
        picks = [(passed[0], labels[passed[0]].reason, items[passed[0]]["title"])]
    elif passed:
        try:
            try:
                cmp = compare(items, passed)
            except Exception:
                cmp = compare(items, passed)    # 서버 오류(500 등)는 일시적인 경우가 많아 한 번 더 시도한다
            def readable(text):     # 프롬프트로 막아도 '5번 후보'가 가끔 남는다 → 기록에서 읽히게 제목으로 바꾼다
                return re.sub(r"(?:후보\s*)?(\d+)번(?:\s*후보)?",
                              lambda m: f"「{items[int(m[1])]['title'][:40]}」" if int(m[1]) in passed else m[0], text)
            drop_reason = {d.index: readable(d.reason) for d in cmp.dropped}
            seen_events = set()
            for p in cmp.picks:
                key = re.sub(r"\W+", "", p.event).lower()
                # 목록 밖 번호, 같은 번호 두 번, 같은 사건 두 번은 코드에서 한 번 더 거른다
                if p.index not in passed or any(p.index == q[0] for q in picks):
                    continue
                if key in seen_events:
                    drop_reason[p.index] = f"이미 고른 사건과 같음 ({p.event})"
                    continue
                if len(picks) == PICK_MAX:
                    drop_reason[p.index] = f"{PICK_MAX}건 초과"
                    continue
                seen_events.add(key)
                picks.append((p.index, readable(p.reason), p.event))
        except Exception as e:
            # 비교가 두 번 다 실패하면 1차 관련도 순으로 고른다 (같은 점수면 최신 글 먼저).
            # 이때는 사건 이름이 없으니 제목 낱말이 많이 겹치는 글을 같은 사건으로 보고 거른다
            drop_reason, picks = {}, []
            compare_note = f" · 2차 비교 실패({type(e).__name__}) → 관련도 순"
            for i in sorted(passed, key=lambda i: (labels[i].score, items[i]["at"]), reverse=True):
                dup = next((j for j, _, _ in picks if same_event_by_title(items[i]["title"], items[j]["title"])), None)
                if dup is not None:
                    drop_reason[i] = f"이미 고른 글과 같은 사건으로 보임 ({items[dup]['title'][:40]})"
                elif len(picks) < PICK_MAX:
                    picks.append((i, f"관련도 {labels[i].score}점: {labels[i].reason}", ""))
                else:
                    drop_reason[i] = f"{PICK_MAX}건 초과 (관련도 순)"
        # S-3·S-5: 1차를 통과한(기준을 만족한) 후보가 남았는데 LLM이 최소 건수보다 덜 골랐으면,
        # 같은 사건으로 보이는 글을 빼고 1차 관련도 순으로 채운다. 1차 탈락 글로는 채우지 않는다
        need = min(PICK_MIN, len(passed)) - len(picks)
        for i in sorted(passed, key=lambda i: (labels[i].score, items[i]["at"]), reverse=True):
            if need <= 0:
                break
            if any(i == j or same_event_by_title(items[i]["title"], items[j]["title"]) for j, _, _ in picks):
                continue
            picks.append((i, f"최소 {PICK_MIN}건 채우기 (1차 관련도 {labels[i].score}점: {labels[i].reason})", ""))
            need -= 1
        chosen = {i for i, _, _ in picks}
        for i in passed:
            if i not in chosen:
                reject(i, "2차 비교", drop_reason.get(i, "다른 후보에 밀림"), labels[i])

    picked = [{**items[i], "category": labels[i].category, "score": labels[i].score,
               "event": event, "why_picked": why} for i, why, event in picks]

    if refilled:
        compare_note += f" · 라벨 빠진 {refilled}건 다시 물어 채움"
    record = {"criteria": CRITERIA, "candidates": len(items), "passed_label": len(passed), "label_refilled": refilled,
              "picked": [{**brief_of(p), "category": p["category"], "score": p["score"],
                          "event": p["event"], "reason": p["why_picked"]} for p in picked],
              "rejected": rejected}
    save_record("select", record)
    cats = Counter(p["category"] for p in picked)
    line = (f"② 선별   {len(items)}건 → 1차 통과 {len(passed)}건 → {len(picked)}건 선택"
            f" ({' · '.join(f'{k} {v}' for k, v in cats.items()) or '없음'}){compare_note}")
    return {"picked": picked, "rejected": rejected, "log": [line]}


def route_after_select(s: dict):
    """고른 소식마다 report 워커를 하나씩 동시에 띄운다(Send). 0건이면 발행으로 바로 간다(R-1)."""
    if not s["picked"]:
        return "publish"
    return [Send("report", {"item": it}) for it in s["picked"]]


def report(s: dict) -> dict:
    """워커 하나 = 소식 한 건. 받는 State는 {"item": ...} 하나뿐이다."""
    it = s["item"]
    short = it["title"][:40]
    ev = build_evidence(it)
    base = {**it, "evidence_text": ev["text"], "evidence_note": ev["note"]}
    if ev["length"] < MIN_EVIDENCE:
        return {"drafted": [{**base, "status": "skipped", "reason": f"근거가 너무 짧음 ({ev['length']}자) · {ev['note']}"}],
                "log": [f"③ 요약   ✘ {short} — 근거 부족 ({ev['note']})"]}
    try:
        d = write_draft(it, ev["text"])
        ratio, retried = korean_ratio(" ".join([d.headline, d.summary, d.impact, d.action])), False
        if ratio < KOREAN_MIN:                  # R-6: 한국어가 아니면 한 번만 다시 요청
            d = write_draft(it, ev["text"], f"직전 답의 한글 비율이 {ratio:.0%}였습니다. 문장을 한국어로 다시 쓰세요.")
            ratio, retried = korean_ratio(" ".join([d.headline, d.summary, d.impact, d.action])), True
    except Exception as e:
        return {"drafted": [{**base, "status": "skipped", "reason": f"요약 호출 실패 ({type(e).__name__})"}],
                "log": [f"③ 요약   ✘ {short} — LLM 실패 ({type(e).__name__})"]}
    status = "drafted" if ratio >= KOREAN_MIN else "skipped"
    entry = {**base, "draft": d.model_dump(), "korean_ratio": round(ratio, 2), "status": status,
             **({"reason": f"한국어 비율 미달 ({ratio:.0%})"} if status == "skipped" else {})}
    mark = "✔" if status == "drafted" else "✘"
    return {"drafted": [entry],
            "log": [f"③ 요약   {mark} {short} — {ev['note']} · 한글 {ratio:.0%}{' (다시 씀)' if retried else ''}"]}


def verify(s: dict) -> dict:
    """요약 워커들이 모두 끝난 뒤 한 번 실행된다(합류 지점). 검수와 함께 ③·④ 기록을 파일에 남긴다."""
    from concurrent.futures import ThreadPoolExecutor
    drafted = s["drafted"]
    save_record("report", [{**brief_of(d), "status": d["status"], "evidence_note": d["evidence_note"],
                            **{k: d[k] for k in ("draft", "korean_ratio", "reason") if k in d}} for d in drafted])
    todo = [d for d in drafted if d["status"] == "drafted"]
    with ThreadPoolExecutor(max_workers=5) as pool:          # 소식끼리는 서로 기다릴 필요가 없어 동시에 검수한다
        results = list(pool.map(verify_one, todo))
    # 발행 순서는 선별 순서(중요한 순)를 따른다. 워커가 끝난 순서로 쌓인 drafted를 되돌린다
    order = {p["url"]: i for i, p in enumerate(s["picked"])}
    results.sort(key=lambda r: order.get(r[0]["url"], 99))
    verified = [r for r, _ in results if r["verdict"] != "drop"]
    save_record("verify", [{**brief_of(r), "verdict": r["verdict"], "problems": r["problems"],
                            **{k: r[k] for k in ("problems_after", "first_draft", "rewritten", "rewrite_error") if k in r}}
                           for r, _ in results])
    passed1 = sum(r["verdict"] == "pass" for r, _ in results)
    summary = f"④ 검수   {len(todo)}건 → 바로 합격 {passed1} · 다시 쓴 뒤 합격 {len(verified) - passed1} · 탈락 {len(todo) - len(verified)}"
    return {"verified": verified, "log": [line for _, line in results] + [summary]}


def publish(s: dict) -> dict:
    """⑤ Discord 웹훅으로 보낸다. 기본은 시험 실행이고 DRY_RUN=0일 때만 실제로 보낸다(P-4)."""
    messages = build_messages(s)
    cards = sum(len(m["embeds"]) for m in messages)
    dry = os.environ.get("DRY_RUN", "1") != "0"
    record = {"dry_run": dry, "messages": messages}
    if s.get("halted"):
        save_record("publish", {**record, "error": s["halted"]})
        return {"published": False, "log": [f"⑤ 발행   ✘ 보내지 않음 — {s['halted']}"]}
    if dry:
        save_record("publish", record)
        return {"published": False, "log": [f"⑤ 발행   시험 실행 — 보내지 않음 (메시지 {len(messages)}개 · 카드 {cards}장, DRY_RUN=0이면 발송)"]}
    webhook = os.environ.get("DISCORD_WEBHOOK_URL")
    if not webhook:
        save_record("publish", {**record, "error": "DISCORD_WEBHOOK_URL 없음"})
        return {"published": False, "log": ["⑤ 발행   ✘ 실패 — DISCORD_WEBHOOK_URL 환경 변수가 없습니다"]}
    ids = []
    for m in messages:
        ok, info = send_discord(webhook, m)
        if not ok:
            save_record("publish", {**record, "sent_ids": ids, "error": info})
            return {"published": False, "log": [f"⑤ 발행   ✘ 실패 — {info} (보낸 메시지 {len(ids)}/{len(messages)})"]}
        ids.append(info)
    save_record("publish", {**record, "sent_ids": ids})
    now = datetime.now(KST)
    remember_sent([it["url"] for it in s.get("verified", [])], now)
    page = write_archive(messages, now)
    return {"published": True, "log": [f"⑤ 발행   ✔ Discord 저장 확인 — 메시지 {len(ids)}개 · 카드 {cards}장 · 기록 {page.parent.name}/{page.name}"]}


# ── 발행 도우미 ──
# Discord 한도 (P-6): 카드 제목 256자, 본문 4096자, 푸터 2048자, 메시지당 카드 10장, 메시지당 카드 글자 합계 6000자
EMBED_TITLE, EMBED_DESC, EMBED_FOOTER, EMBEDS_PER_MSG, MSG_TOTAL = 256, 4096, 2048, 10, 6000
COLORS = {"엔진": 0x0E7AFE, "도구": 0x2EA043, "라이브러리": 0x8957E5, "플랫폼·정책": 0xD29922, "기술 사례": 0x1B998B}


def cut(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def embed_size(e: dict) -> int:
    return len(e.get("title", "")) + len(e.get("description", "")) + len(e.get("footer", {}).get("text", ""))


def build_messages(s: dict) -> list:
    """머리말 카드 1장 + 소식마다 카드 1장(P-1, P-2). 한도를 넘으면 메시지를 나눈다."""
    items = s.get("verified", [])
    today = datetime.now(KST)
    dropped = sum(1 for d in s.get("drafted", []) if d["status"] != "drafted")
    head_lines = [f"후보 {len(s['collected'])}건 중 **{len(items)}건**을 골라 요약했습니다."]
    if not items:                                           # P-3: 소식이 없는 주에도 보낸다 (살아 있다는 신호)
        head_lines = [f"이번 주는 새 기술 소식이 없습니다. (후보 {len(s['collected'])}건을 살펴봤습니다)"]
    if dropped:
        head_lines.append(f"근거 부족·검수 탈락으로 {dropped}건은 뺐습니다.")
    head_lines.append("요약은 AI가 쓰고 자동 검수를 거쳤습니다. 자세한 내용은 원문 링크를 확인하세요.")
    embeds = [{"title": f"🎮 언리얼 개발자 주간 브리핑 · {today:%Y-%m-%d}",
               "description": "\n".join(head_lines), "color": 0x313338}]
    for it in items:
        d = it["draft"]
        body = f"{d['summary']}\n\n💡 **영향** {d['impact']}\n✅ **이번 주 할 일** {d['action']}"
        embeds.append({
            "title": cut(d["headline"], EMBED_TITLE),
            "url": it["url"],
            "description": cut(body, EMBED_DESC),
            "color": COLORS.get(it.get("category"), 0x5865F2),
            "footer": {"text": cut(f"{it['source']} · {it['at'].astimezone(KST):%Y-%m-%d} · {it.get('category', '')}", EMBED_FOOTER)},
        })
    messages, cur = [], []
    for e in embeds:
        if cur and (len(cur) == EMBEDS_PER_MSG or sum(map(embed_size, cur)) + embed_size(e) > MSG_TOTAL):
            messages.append(cur)
            cur = []
        cur.append(e)
    messages.append(cur)
    return [{"username": "언리얼 주간 브리핑", "embeds": m, "allowed_mentions": {"parse": []}} for m in messages]


def send_discord(webhook: str, message: dict) -> tuple[bool, str]:
    """wait=true로 보내 Discord가 저장했는지 확인한다(P-5). 204는 '받았음'일 뿐 저장 보장이 아니다.
    실패해도 오류 문구에 웹훅 주소(비밀값)가 섞이지 않게 상태 코드만 남긴다."""
    import time
    for attempt in range(2):
        try:
            r = requests.post(webhook, params={"wait": "true"}, json=message, timeout=20)
        except Exception as e:
            return False, f"요청 실패 ({type(e).__name__})"
        if r.status_code == 429 and attempt == 0:          # 너무 자주 보냄 → 알려 준 시간만큼 쉬고 한 번 더
            time.sleep(min(float(r.json().get("retry_after", 2)), 10))
            continue
        if r.status_code == 200 and r.json().get("id"):
            return True, r.json()["id"]
        return False, f"HTTP {r.status_code} {r.text[:200]}"
    return False, "HTTP 429 (재시도 후에도 제한)"


def build():
    g = StateGraph(Brief)
    for name in ("collect", "select", "report", "verify", "publish"):
        g.add_node(name, globals()[name])
    g.add_edge(START, "collect")
    g.add_edge("collect", "select")
    g.add_conditional_edges("select", route_after_select, ["report", "publish"])
    g.add_edge("report", "verify")
    g.add_edge("verify", "publish")
    g.add_edge("publish", END)
    return g


INIT = {"days": 7, "collected": [], "picked": [], "rejected": [], "drafted": [], "verified": [], "published": False,
        "halted": "", "log": []}


def run(**changes) -> dict:
    return build().compile().invoke({**INIT, **changes})


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("OPENAI_API_KEY")):
        # 키 없이 끝까지 돌면 '소식 없음' 카드만 남는다. 시작할 때 바로 알려 주고 실패로 끝낸다
        print("GEMINI_API_KEY 또는 OPENAI_API_KEY 환경 변수가 없습니다. 키 없이 확인하려면: python -m pytest")
        sys.exit(1)
    days = next((int(a) for a in sys.argv[1:] if a.isdigit()), 7)
    result = run(days=days)
    for line in result["log"]:
        print(line)
    if "--items" in sys.argv:
        for it in sorted(result["collected"], key=lambda x: x["at"], reverse=True):
            print(f"  [{it['source']}] {it['at'].astimezone(KST):%m-%d} {it['title'][:70]} ({len(it['summary'])}자)")
    if "--preview" in sys.argv:                     # 보낼 카드를 터미널에서 미리 본다
        for m in build_messages(result):
            for e in m["embeds"]:
                print(f"\n┃ {e['title']}" + (f"\n┃ 🔗 {e['url']}" if e.get("url") else ""))
                for ln in e["description"].splitlines():
                    print(f"┃ {ln}")
                if e.get("footer"):
                    print(f"┃ — {e['footer']['text']}")
    if "--drafts" in sys.argv:
        print("\n[요약]")
        for d in result["drafted"]:
            print(f"■ [{d['source']}] {d['title'][:60]}\n  근거: {d['evidence_note']}")
            if "draft" in d:
                x = d["draft"]
                print(f"  제목: {x['headline']}\n  요약: {x['summary']}\n  영향: {x['impact']}\n  할 일: {x['action']}"
                      f"\n  사실: {x['facts']}\n  근거 문장: {x['evidence']}")
            if d["status"] != "drafted":
                print(f"  ✘ 제외: {d.get('reason')}")
    if "--picks" in sys.argv:
        print("\n[선택]")
        for p in result["picked"]:
            print(f"  ✔ [{p['category']}·{p['score']}점] [{p['source']}] {p['title'][:60]}\n      ↳ {p['why_picked']}")
        print("[탈락]")
        for r in result["rejected"]:
            tag = f"{r.get('category', '-')}·{r.get('score', '-')}점"
            print(f"  ✘ {r['stage']} [{tag}] [{r['source']}] {r['title'][:50]}\n      ↳ {r['reason']}")
    if result["halted"] or (os.environ.get("DRY_RUN", "1") == "0" and not result["published"]):
        sys.exit(1)                                 # 중간 단계나 실제 발송이 실패하면 스케줄러(Actions)가 알아채도록 실패로 끝낸다
