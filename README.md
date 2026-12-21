# 🎮 UE Weekly Brief

**언리얼 엔진 게임 클라이언트 개발자를 위한 AI 주간 기술 브리핑 에이전트**

흩어진 엔진·도구·업계 소식을 매주 모아서, 독자에게 필요한 3\~5건을 고르고, 한국어로 요약한 뒤, 사실을 검수해서 Discord로 보냅니다.

[![weekly-briefing](https://github.com/zslayer-dev/ue-weekly-brief/actions/workflows/weekly.yml/badge.svg)](https://github.com/zslayer-dev/ue-weekly-brief/actions/workflows/weekly.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1.2-1C3C3C)
![Gemini](https://img.shields.io/badge/LLM-Gemini%203.5%20Flash--Lite-8E75B2?logo=googlegemini&logoColor=white)
![Discord](https://img.shields.io/badge/Publish-Discord-5865F2?logo=discord&logoColor=white)

<p align="center">
  <img src="docs/discord_2026-12-21.png" alt="Discord로 발행된 주간 브리핑" width="560">
</p>

---

## 왜 만들었나

언리얼로 일하는 클라이언트 개발자가 챙겨야 할 변화는 여러 곳에 흩어져 있습니다. 엔진 새 버전, MSVC·Rider 같은 빌드 도구, ImGui·DXC 같은 C++ 라이브러리, 스토어 정책이 각각 공식 블로그, 유튜브, GitHub 릴리스, 업계 매체에 따로 올라옵니다.

그런데 그 대부분은 인사·투자 같은 회사 소식이거나 다른 직군용 내용입니다. 한 주 동안 31건을 직접 분류해 보니 **기술 소식은 6\~7건뿐**이었습니다. 이 에이전트는 그 몇 건을 대신 골라, **"그래서 이번 주에 무엇을 확인하면 되는가"** 까지 정리해 줍니다.

## 주요 기능

| | 기능 | 설명 |
|---|---|---|
| 📥 | **수집** | RSS 5곳 + GitHub 릴리스 API + Hacker News API. 소스가 실패하거나 0건이어도 로그에 구분해 남기고 계속 진행 |
| 🎯 | **2단계 선별** | ① 글마다 따로 분류·관련도(0\~3점)·이유를 매겨 관심 밖 글을 거르고, ② 남은 후보끼리 비교해 3\~5건을 고름. 같은 사건(블로그 글과 영상)은 하나만 남김 |
| ✍️ | **병렬 요약** | LangGraph `Send`로 소식마다 워커를 띄움. 요약에 **💡 영향**(독자에게 주는 의미)과 **✅ 이번 주 할 일**을 함께 씀 |
| 🔍 | **이중 검수** | 코드 검사(숫자·인용이 근거에 실제로 있는가) + 별도 LLM 검사(추측을 단정으로, 과장, 없는 문서). 불합격이면 1회 다시 쓰고, 또 떨어지면 그 소식만 뺌 |
| 📨 | **발행** | Discord 웹훅 카드. `wait=true`로 저장까지 확인하고 Discord 한도(카드 10장·6000자)에 맞춰 메시지를 나눔 |
| ⏰ | **자동 실행** | GitHub Actions로 매주 월요일 07:30 KST. 실행 기록은 아티팩트로 보관 |

## 구조

```mermaid
flowchart LR
    subgraph collect["① 수집"]
        R[RSS 5곳] --> C[정규화 · 중복 제거]
        G[GitHub Releases] --> C
        H[Hacker News] --> C
    end
    C --> S["② 선별<br/>라벨 → 비교"]
    S -->|0건| P
    S -->|Send| W1["③ 요약 워커"]
    S -->|Send| W2["③ 요약 워커"]
    W1 -. "robots.txt 확인 후 원문" .-> WEB[(원문)]
    W1 --> V["④ 검수<br/>코드 + LLM<br/>1회 다시 쓰기"]
    W2 --> V
    V --> P["⑤ 발행"]
    P --> D[Discord]
    S & V & P -.-> F[(runs/*.json<br/>선별·검수 기록)]
```

## 설계에서 신경 쓴 점

**🧪 검수는 "잡는 것"보다 "맞는 걸 떨어뜨리지 않는 것"이 더 어려웠습니다**
- 실제 데이터에서 다시 쓰기가 일어난 경우는 대부분 검사 쪽 오탐이었습니다. 예를 들어 릴리스 노트의 `**Shader Model 6.10**`을 굵게 표시 없이 인용하면 인용 대조에서 걸렸습니다.
- 찾아낸 오탐은 모두 [`test_verify.py`](test_verify.py)에 "합격해야 하는 사례"로 넣었습니다. 버그를 고칠 때 회귀 테스트를 추가하는 것과 같은 방식입니다.

| 일부러 틀린 요약 | 잡은 쪽 |
|---|---|
| 없는 버전 번호 · 없는 출시일 · 숫자 바꿈 · 지어낸 인용 | 코드 검사 |
| 과장된 영향 · 예정을 확정으로 · 없는 문서를 할 일로 | LLM 검사 |
| 정상 요약 · 독자 맥락 언급 (합격해야 함) | 둘 다 통과 |

→ **9/9 기대대로 판정.** 두 검사가 잡는 범위가 달라서 둘 다 필요합니다.

**🤝 수집 예의**
- RSS와 공식 API만 씁니다.
- 원문을 가져오기 전에 robots.txt를 확인합니다. 일반 수집기 규칙뿐 아니라 **AI 수집기(GPTBot·ClaudeBot 등) 차단도 따릅니다.** 원문이 LLM에 들어가기 때문입니다. 차단한 사이트는 RSS 소개 글만 씁니다.

**🗣️ 추측은 추측으로**
- 원문이 "appears to update"라면 요약도 "…하는 것으로 보입니다"로 씁니다. 작성 규칙과 검수 기준 양쪽에 넣었습니다.

**📋 기준대로 골랐는지 확인할 수 있게**
- 선별 기준을 문장으로 정의했습니다. 모든 후보의 분류·점수·탈락 이유를 [`runs/`](runs/)에 남겨, 사람이 나중에 확인할 수 있습니다.

## 빠르게 실행해 보기

```bash
pip install -r requirements.txt

# 환경 변수: GEMINI_API_KEY (또는 OPENAI_API_KEY), DISCORD_WEBHOOK_URL
python newsletter.py --preview          # 시험 실행: 보낼 카드를 터미널에 출력 (발송 안 함)
python newsletter.py 30 --picks         # 최근 30일 · 선별 결과(점수·탈락 이유)까지 출력
DRY_RUN=0 python newsletter.py          # 실제 발송
python test_verify.py --flow            # 검수 시험: 일부러 틀린 요약 9건
```

## 파일

| 파일 | 내용 |
|---|---|
| [`newsletter.py`](newsletter.py) | 에이전트 전체 (수집 → 선별 → 요약 → 검수 → 발행) |
| [`test_verify.py`](test_verify.py) | 검수 시험: 틀린 요약을 넣어 걸러 내는지 확인 |
| [`probe_sources.py`](probe_sources.py) | 소스 후보 12곳 측정 (글 수, 소개 글 길이) |
| [`REPORT.md`](REPORT.md) | 프로젝트 보고서: 소스 채택표, 선별 기록, 실행 기록, 회고 |
| [`PRD.md`](PRD.md) | 요구사항 문서 |
| [`runs/`](runs/) | 실행 기록 (선별 점수·라벨·탈락 이유, 요약, 검수 판정, 보낸 카드) |
| [`.github/workflows/weekly.yml`](.github/workflows/weekly.yml) | 매주 자동 실행 |

## 기술 스택

Python 3.12 · LangGraph (StateGraph, `Send` 병렬 실행) · OpenAI SDK 구조화 출력(Pydantic) + Gemini OpenAI 호환 API · feedparser · Discord Webhook · GitHub Actions

---

<sub>LLM 에이전트 교육 과정의 프로젝트 과제로 만들었습니다. 요약은 AI가 작성하므로, 자세한 내용은 각 카드의 원문 링크를 확인하세요.</sub>
