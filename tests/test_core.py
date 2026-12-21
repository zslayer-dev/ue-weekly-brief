"""LLM·네트워크 없이 도는 부분의 단위 테스트.

LLM 판정까지 보는 검수 시험은 루트의 test_verify.py (키 필요).
"""
from datetime import datetime, timezone
from urllib.robotparser import RobotFileParser

import pytest

import newsletter as nl

EVIDENCE = ("출처: 시험 · 발행일 2026-12-10\n"
            "제목: Example Engine 5.9 adds faster shader compilation\n"
            "소개 글: Example Engine 5.9 reduces shader compile times by up to **30%** on large projects. "
            "See the [release notes](https://example.com/notes) for v1.10.2611.")

DRAFT = {"headline": "Example Engine 5.9 셰이더 컴파일 단축",
         "summary": "UE5 사용자도 참고할 만한 소식으로, 셰이더 컴파일 시간을 최대 30% 줄입니다.",
         "impact": "셰이더가 많은 프로젝트에 도움이 됩니다.",
         "action": "원문에서 지원 플랫폼을 확인해 보세요.",
         "facts": ["5.9", "30%", "2026-12-10", "1.10"],
         "evidence": ["Example Engine 5.9 reduces shader compile times by up to 30% on large projects.",
                      "See the release notes for v1.10.2611."]}


# ── 숫자·인용 대조 (검수의 코드 검사) ──
def test_numbers_in_splits_dates_and_keeps_versions():
    assert nl.numbers_in("2026-12-18, v1.10.2611, 1,200명") == {"2026", "12", "18", "1.10.2611", "1200"}


def test_code_check_passes_good_draft():
    # 마크다운(**, 링크)을 벗긴 인용, 버전 앞부분(UE5의 5, 1.10), 발행일 모두 통과해야 한다
    assert nl.code_check(DRAFT, EVIDENCE) == []


@pytest.mark.parametrize("field, value, expected", [
    ("summary", "셰이더 컴파일 시간을 최대 50% 줄입니다.", "숫자 '50'"),
    ("headline", "Example Engine 6.0 출시", "숫자 '6.0'"),
    ("action", "1월 15일까지 업데이트하세요.", "숫자 '15'"),
])
def test_code_check_catches_numbers_not_in_evidence(field, value, expected):
    problems = nl.code_check({**DRAFT, field: value}, EVIDENCE)
    assert any(expected in p for p in problems)


def test_code_check_catches_made_up_quote():
    problems = nl.code_check({**DRAFT, "evidence": ["Compile times are cut in half."]}, EVIDENCE)
    assert any("근거 문장" in p for p in problems)


# ── 한국어 확인 ──
def test_korean_ratio_ignores_proper_nouns():
    assert nl.korean_ratio("Unreal Engine 5.9가 정식 출시되었습니다. ImGui v1.93.1도 나왔습니다.") == 1.0


def test_stray_letters_catches_mixed_script():
    # 12/21 30일 시험에서 실제로 나온 문장
    assert nl.stray_letters("하드웨어 가속 मैट릭스 연산을 위한 LinAlg Matrix") == "मट"
    assert nl.stray_letters("행렬 연산을 위해 行列을 쓴다") == "行列"


def test_stray_letters_allows_normal_text_and_evidence_letters():
    assert nl.stray_letters("Unreal Engine 5.9 출시 · Pokémon 협업 — α 블렌딩 💡 ✅ 「원문」") == ""
    assert nl.stray_letters("「ドラゴン」 개발사 발표", evidence="Dragon (ドラゴン) studio") == ""


def test_code_check_reports_stray_letters():
    d = {"headline": "제목", "summary": "가속 मैट릭스 연산", "impact": "", "action": "", "facts": [], "evidence": []}
    assert any("섞임" in p for p in nl.code_check(d, "matrix ops"))


def test_korean_ratio_low_for_english_sentence():
    assert nl.korean_ratio("Unreal Engine 5.9 has been released with new editor features.") < nl.KOREAN_MIN


# ── 선별 도우미 ──
def test_same_event_by_title():
    assert nl.same_event_by_title("Unreal Engine 5.9 Released", "Unreal Engine 5.9 is now available")
    assert not nl.same_event_by_title("Unreal Engine 5.9 Released", "DirectXShaderCompiler v1.10.2611")


def test_drop_duplicates_ignores_utm_and_trailing_slash():
    items = [{"url": "https://a.com/x/?utm_source=rss"}, {"url": "https://a.com/x"}, {"url": "https://a.com/y"}]
    assert len(nl.drop_duplicates(items)) == 2


# ── 원문 가져오기 판정 ──
def _robots(text: str) -> RobotFileParser:
    rp = RobotFileParser()
    rp.parse(text.splitlines())
    return rp


def test_robots_respects_ai_crawler_block(monkeypatch):
    monkeypatch.setitem(nl._robots_cache, "https://news.example",
                        _robots("User-agent: *\nDisallow: /search\n\nUser-agent: GPTBot\nDisallow: /\n"))
    ok, why = nl.robots_verdict("https://news.example/article/1")
    assert not ok and "AI" in why


def test_robots_allows_when_open(monkeypatch):
    monkeypatch.setitem(nl._robots_cache, "https://blog.example", _robots("User-agent: *\nDisallow: /admin\n"))
    assert nl.robots_verdict("https://blog.example/post")[0]


def test_robots_unknown_means_no(monkeypatch):
    monkeypatch.setitem(nl._robots_cache, "https://cf.example", None)     # 403 등으로 못 읽은 경우
    assert not nl.robots_verdict("https://cf.example/x")[0]


def test_extract_body_prefers_article_paragraphs():
    html = ("<nav><p>메뉴 메뉴 메뉴 메뉴 메뉴 메뉴 메뉴 메뉴 메뉴 메뉴 메뉴 메뉴 메뉴 메뉴</p></nav>"
            "<p>바깥 문단입니다. 이 문단은 article 밖에 있어서 쓰이지 않아야 합니다.</p>"
            "<article><p>본문 첫 문단입니다. 마흔 글자는 넘어야 본문으로 인정되므로 이 문장은 일부러 길게 씁니다.</p>"
            "<p>짧음</p><script>var x = 1;</script></article>")
    body = nl.extract_body(html)
    assert body.startswith("본문 첫 문단") and "바깥" not in body and "짧음" not in body


# ── 1차 라벨: LLM이 빠뜨린 후보 다시 묻기 ──
def _fake_ask(drop_first_time, fail_retry=False):
    """LLM 대신 쓰는 가짜 ask. 첫 호출에선 drop_first_time 번호를 빼고 답한다."""
    calls = []

    def ask(system, user, schema):
        idx = [int(line.split(".")[0]) for line in user.splitlines() if line[:1].isdigit()]
        calls.append(idx)
        if len(calls) > 1 and fail_retry:
            raise RuntimeError("500")
        skip = drop_first_time if len(calls) == 1 else set()
        return nl.Labels(labels=[nl.Label(index=i, category="엔진", score=3, reason="시험")
                                 for i in idx if i not in skip])
    return ask, calls


def _items(n):
    return [{"kind": "rss", "source": "시험", "title": f"글 {i}", "summary": ""} for i in range(n)]


def test_label_all_reasks_only_missing(monkeypatch):
    ask, calls = _fake_ask({4})
    monkeypatch.setattr(nl, "ask", ask)
    labels, refilled = nl.label_all(_items(5))
    assert sorted(labels) == [0, 1, 2, 3, 4] and refilled == 1
    assert calls == [[0, 1, 2, 3, 4], [4]]


def test_label_all_keeps_first_answers_when_retry_fails(monkeypatch):
    ask, calls = _fake_ask({4}, fail_retry=True)
    monkeypatch.setattr(nl, "ask", ask)
    labels, refilled = nl.label_all(_items(5))
    assert sorted(labels) == [0, 1, 2, 3] and refilled == 0


def test_label_all_no_retry_when_complete(monkeypatch):
    ask, calls = _fake_ask(set())
    monkeypatch.setattr(nl, "ask", ask)
    labels, refilled = nl.label_all(_items(3))
    assert sorted(labels) == [0, 1, 2] and refilled == 0 and len(calls) == 1


# ── 발행 카드 ──
def _verified(n, title_len=30, body_len=200):
    it = {"url": "https://example.com", "source": "시험", "at": datetime(2026, 12, 21, tzinfo=timezone.utc),
          "category": "엔진",
          "draft": {"headline": "가" * title_len, "summary": "나" * body_len, "impact": "다", "action": "라"}}
    return [it] * n


def test_build_messages_empty_week_still_sends_header():
    msgs = nl.build_messages({"collected": [1] * 31, "verified": [], "drafted": []})
    assert len(msgs) == 1 and "새 기술 소식이 없습니다" in msgs[0]["embeds"][0]["description"]


def test_build_messages_respects_discord_limits():
    msgs = nl.build_messages({"collected": [1] * 80, "verified": _verified(12, 300, 1500), "drafted": []})
    for m in msgs:
        assert len(m["embeds"]) <= nl.EMBEDS_PER_MSG
        assert sum(map(nl.embed_size, m["embeds"])) <= nl.MSG_TOTAL
        assert all(len(e["title"]) <= nl.EMBED_TITLE for e in m["embeds"])
        assert m["allowed_mentions"] == {"parse": []}
    assert sum(len(m["embeds"]) for m in msgs) == 13


def test_publish_halted_run_never_sends(tmp_path, monkeypatch):
    """선별 LLM이 통째로 실패한 주를 '소식 없음' 카드로 보내면 안 된다."""
    monkeypatch.setattr(nl, "RUNS_DIR", tmp_path)
    monkeypatch.setenv("DRY_RUN", "0")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://example.invalid/webhook")
    monkeypatch.setattr(nl, "send_discord", lambda *a: pytest.fail("보내면 안 됨"))
    out = nl.publish({"collected": [1] * 20, "verified": [], "drafted": [], "halted": "선별 단계 LLM 호출 실패 (RuntimeError)"})
    assert out["published"] is False and "보내지 않음" in out["log"][0]


# ── 보낸 글 기억과 아카이브 ──
def test_remember_sent_and_prune(tmp_path, monkeypatch):
    monkeypatch.setattr(nl, "SENT_PATH", tmp_path / "sent.json")
    nl.remember_sent(["https://a.com/old"], datetime(2026, 6, 1, tzinfo=nl.KST))
    nl.remember_sent(["https://a.com/new/?utm_source=rss"], datetime(2026, 12, 21, tzinfo=nl.KST))
    sent = nl.load_sent()
    assert nl.link_key("https://a.com/new") in sent and nl.link_key("https://a.com/old") not in sent


def test_archive_markdown_and_index(tmp_path, monkeypatch):
    monkeypatch.setattr(nl, "ARCHIVE_DIR", tmp_path)
    msgs = nl.build_messages({"collected": [1] * 10, "verified": _verified(2), "drafted": []})
    page = nl.write_archive(msgs, datetime(2026, 12, 21, tzinfo=nl.KST))
    text = page.read_text(encoding="utf-8")
    assert page.name == "2026-W52.md"
    assert text.count("\n### [") == 2 and "후보 10건" in text
    assert "2026-W52" in (tmp_path / "README.md").read_text(encoding="utf-8")


def test_archive_same_week_appends_instead_of_overwriting(tmp_path, monkeypatch):
    monkeypatch.setattr(nl, "ARCHIVE_DIR", tmp_path)

    def week(urls):
        items = [dict(it, url=u) for it, u in zip(_verified(len(urls)), urls)]
        return nl.build_messages({"collected": [1] * 10, "verified": items, "drafted": []})

    nl.write_archive(week(["https://a.com/1", "https://a.com/2"]), datetime(2026, 12, 21, 7, 30, tzinfo=nl.KST))
    page = nl.write_archive(week(["https://a.com/2", "https://a.com/3"]), datetime(2026, 12, 23, 9, 0, tzinfo=nl.KST))
    nl.write_archive(week(["https://a.com/3"]), datetime(2026, 12, 23, 9, 5, tzinfo=nl.KST))  # 새 글 없음 → 그대로
    text = page.read_text(encoding="utf-8")
    assert [u for u in ("https://a.com/1", "https://a.com/2", "https://a.com/3") if text.count(f"]({u})") == 1] == \
        ["https://a.com/1", "https://a.com/2", "https://a.com/3"]
    assert text.count("## 추가 발송 · 2026-12-23 09:00") == 1 and "09:05" not in text
    assert "· 3건" in (tmp_path / "README.md").read_text(encoding="utf-8")


def test_escape_tilde_keeps_intended_strikethrough():
    assert nl.escape_tilde("0~3점, 3~5건") == r"0\~3점, 3\~5건"
    assert nl.escape_tilde("~~취소~~") == "~~취소~~"
