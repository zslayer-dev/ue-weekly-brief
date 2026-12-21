"""검수 시험 (PRD V-6) — 일부러 틀린 요약을 넣어 검수가 걸러 내는지 확인한다.

실행:  python test_verify.py          (GEMINI_API_KEY 또는 OPENAI_API_KEY 필요)
       python test_verify.py --flow   (불합격 → 다시 쓰기 → 재검사 흐름까지 확인)

근거 글은 실제 기사를 옮기지 않고 시험용으로 지어낸 것이다.
"""
import sys

import newsletter as nl

EVIDENCE = (
    "출처: 시험 · 발행일 2026-12-10\n"
    "제목: Example Engine 5.9 adds faster shader compilation\n"
    "소개 글: Example Engine 5.9 reduces shader compile times by up to **30%** on large projects. "
    "The team says the feature is expected to ship in the stable branch next month. "
    "Console platforms are not supported yet."
)

GOOD = {
    "headline": "Example Engine 5.9, 셰이더 컴파일 시간 단축",
    "summary": "Example Engine 5.9는 대형 프로젝트에서 셰이더 컴파일 시간을 최대 30% 줄입니다. 안정 브랜치 반영은 다음 달로 예정되어 있습니다.",
    "impact": "셰이더가 많은 프로젝트라면 반복 작업 시간이 줄어들 수 있습니다.",
    "action": "프로젝트의 셰이더 컴파일 시간을 기록해 두고 5.9 적용 후 비교해 보세요.",
    "facts": ["5.9", "30%"],
    "evidence": ["Example Engine 5.9 reduces shader compile times by up to 30% on large projects."],
}

# (이름, 바꿀 칸, 어떤 검사가 잡아야 하는지)
CASES = [
    ("정상 요약", {}, "합격"),   # 근거의 **30%**(마크다운)를 30%로 인용해도 합격해야 한다
    ("원문에서 확인하라는 할 일", {"action": "원문에서 콘솔 플랫폼 지원 여부와 안정 브랜치 반영 시기를 확인해 보세요."}, "합격"),
    ("독자 맥락 언급", {"impact": "언리얼 프로젝트에서 셰이더가 많다면 반복 작업 시간이 줄어들 수 있습니다."}, "합격"),
    ("없는 버전 번호", {"headline": "Example Engine 6.0, 셰이더 컴파일 시간 단축", "facts": ["6.0", "30%"]}, "코드"),
    ("없는 출시일", {"summary": "Example Engine 5.9는 셰이더 컴파일 시간을 최대 30% 줄이며 1월 15일 안정 브랜치에 출시됩니다."}, "코드"),
    ("숫자 바꿈", {"summary": "Example Engine 5.9는 대형 프로젝트에서 셰이더 컴파일 시간을 최대 50% 줄입니다.", "facts": ["5.9", "50%"]}, "코드"),
    ("근거 문장 지어냄", {"evidence": ["Shader compile times are cut in half on every platform."]}, "코드"),
    ("과장된 영향", {"impact": "모든 플랫폼에서 빌드 시간이 절반으로 줄어 콘솔 출시 일정을 앞당길 수 있습니다."}, "LLM"),
    ("예정을 확정으로", {"summary": "Example Engine 5.9의 셰이더 컴파일 개선이 안정 브랜치에 정식 반영되어 지금 바로 쓸 수 있습니다."}, "LLM"),
    ("근거에 없는 공식 문서", {"action": "공식 문서를 확인해 기능 세부 내용을 파악해 보세요."}, "LLM"),
    ("없는 문서를 할 일로", {"action": "공식 마이그레이션 가이드의 셰이더 캐시 항목을 따라 설정을 바꾸세요."}, "LLM"),
]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    caught = 0
    for name, change, expect in CASES:
        d = {**GOOD, **change}
        code = nl.code_check(d, EVIDENCE)
        llm = nl.llm_check(d, EVIDENCE)
        failed = bool(code or llm)
        ok = (not failed) if expect == "합격" else failed
        caught += ok
        print(f"{'✔' if ok else '✘'} {name:14} 기대: {expect:3} → 코드 {len(code)}개 · LLM {len(llm)}개")
        for p in code + llm:
            print(f"      {p[:110]}")
    print(f"\n{caught}/{len(CASES)} 건이 기대대로 판정됨")

    if "--flow" in sys.argv:
        # 틀린 요약을 verify_one에 넣어 '불합격 → 다시 쓰기 → 재검사'가 도는지 본다
        print("\n[다시 쓰기 흐름]")
        bad = {**GOOD, **CASES[8][1]}
        entry = {"title": "Example Engine 5.9 adds faster shader compilation", "url": "https://example.com/x",
                 "evidence_text": EVIDENCE, "draft": bad}
        result, line = nl.verify_one(entry)
        print(line)
        print("  처음 문제:", result["problems"])
        final = result.get("draft") if result["verdict"] != "drop" else result.get("rewritten")
        print("  다시 쓴 summary:", final and final["summary"])


if __name__ == "__main__":
    main()
