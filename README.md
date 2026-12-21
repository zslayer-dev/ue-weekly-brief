# UE Weekly Brief

언리얼 엔진 클라이언트 개발자용 주간 기술 소식 브리핑 봇.
매주 월요일 아침에 엔진·빌드 도구·C++ 라이브러리·그래픽스 API 관련 소식을 3\~5건 골라 한국어로 요약해서 Discord에 올린다.

[![weekly-briefing](https://github.com/zslayer-dev/ue-weekly-brief/actions/workflows/weekly.yml/badge.svg)](https://github.com/zslayer-dev/ue-weekly-brief/actions/workflows/weekly.yml)
[![tests](https://github.com/zslayer-dev/ue-weekly-brief/actions/workflows/tests.yml/badge.svg)](https://github.com/zslayer-dev/ue-weekly-brief/actions/workflows/tests.yml)

<img src="docs/discord_2026-12-21.png" alt="Discord 발행 화면" width="520">

지난 브리핑은 [`archive/`](archive/)에서 볼 수 있다.

## 배경

엔진 업데이트, MSVC나 Rider 같은 도구 변경, ImGui·DXC 같은 라이브러리 릴리스, DirectX·Vulkan 소식이 각각 다른 곳에 올라온다. 업계 매체 기사는 대부분 인사·투자·판매량 이야기라 실제로 챙길 만한 건 적다. 한 주 치 31건을 직접 분류해 봤더니 기술 관련은 6\~7건 정도였다. 이걸 매주 사람이 훑는 대신 에이전트에게 맡겨 봤다.

## 동작 방식

LangGraph로 다섯 단계를 이었다.

1. **수집**: RSS 9곳(UE 공식 뉴스·유튜브, Game Developer, MS C++·DirectX 블로그, Rider 블로그, AMD GPUOpen, Khronos, Graphics Programming weekly)과 GitHub 릴리스 API, Hacker News 검색 API에서 최근 7일 글을 모은다. 이전에 보낸 글은 여기서 뺀다.
2. **선별**: 두 번에 나눠 거른다.
   - 먼저 글마다 따로 분류와 관련도(0\~3)를 매겨 관심 밖 글을 뺀다. LLM이 답에서 빠뜨린 글은 그것만 모아 한 번 더 묻는다.
   - 남은 후보를 한 번에 비교해 3\~5건을 고른다. 같은 발표를 다룬 블로그 글과 영상은 하나만 남긴다.
3. **요약**: 고른 글마다 `Send`로 워커를 띄워 병렬로 요약한다. 요약 외에 "독자에게 어떤 의미인지"와 "이번 주에 해 볼 일"을 한 줄씩 붙인다.
4. **검수**: 코드 검사와 LLM 검사를 둘 다 돌린다. 불합격하면 지적 사항을 주고 한 번 다시 쓰게 하고, 또 떨어지면 그 글만 뺀다.
5. **발행**: Discord 웹훅으로 보낸다. `wait=true`로 저장까지 확인한다.

```mermaid
flowchart LR
    R[RSS 9곳] --> C[수집]
    G[GitHub Releases] --> C
    H[Hacker News] --> C
    C --> S[선별]
    S -->|글마다 Send| W[요약]
    W --> V[검수]
    V --> P[발행]
    P --> D[Discord]
    S -.-> F[(runs/*.json)]
    V -.-> F
```

### 왜 이 구조인가

도구를 스스로 골라 가며 반복하는 에이전트(ReAct 루프)가 아니라, 단계가 고정된 파이프라인에 병렬 처리(`Send`)만 얹었다.
- 매주 하는 일과 순서가 정해져 있다. 수집 → 선별 → 요약 → 검수 → 발행에서 LLM이 순서를 정할 이유가 없다.
- LLM은 판단만 맡는다(분류·비교·요약·검수). 수집, 중복 제거, 숫자 대조, 발송처럼 정답이 있는 일은 코드가 한다.
- 그래서 한 주 실행의 LLM 호출 수가 거의 정해진다. 라벨 1\~2회, 비교 1회, 글마다 요약·검수 2\~4회 정도다. 비용과 실행 시간을 미리 알 수 있다.
- 요약만 `Send`로 글마다 워커를 띄운다. 글끼리 서로 기다릴 필요가 없기 때문이다.

선별 점수와 탈락 이유, 요약, 검수 결과는 실행할 때마다 `runs/`에 JSON으로 남는다. 왜 이 글이 뽑혔는지 나중에 확인하려고 만든 기록이다.

실제로 보낸 뒤에는 Actions가 세 가지를 저장소에 커밋한다.
- 보낸 글 주소(`state/sent.json`): 다시 실행하거나 수집 기간이 겹쳐도 같은 글을 또 보내지 않는다.
- 그 주의 브리핑(`archive/YYYY-Www.md`): 같은 주에 손으로 다시 보내면 덮어쓰지 않고 "추가 발송"으로 이어 붙인다.
- 실행 기록(`runs/`)

## 만들면서 정한 것들

**검수는 코드와 LLM을 같이 쓴다.**
- 숫자나 버전 번호, 인용문이 근거 글에 실제로 있는지는 코드로 대조하는 게 확실하다.
- "출시 예정"을 "출시됐다"로 바꿔 쓴 것이나 효과를 부풀린 것은 코드로는 못 잡는다.
- 일부러 틀린 요약으로 시험해 보니([`test_verify.py`](test_verify.py)) 두 검사가 잡는 범위가 겹치지 않았다.

**오탐 사례는 테스트로 남겼다.** 실제 데이터를 돌려 보니 문제는 오히려 검사 쪽에서 더 나왔다.
- 릴리스 노트의 `**Shader Model 6.10**`을 LLM이 굵게 표시 없이 인용하면 인용 대조에서 떨어졌다.
- 고칠 때마다 해당 사례를 "합격해야 하는 케이스"로 테스트에 추가했다.

**원문은 필요할 때만, robots.txt를 확인하고 가져온다.**
- 소개 글이 짧을 때만 원문 페이지를 가져온다.
- AI 크롤러(GPTBot, ClaudeBot 등)를 막아 둔 사이트는 일반 크롤러에 열려 있어도 가져오지 않는다. 원문이 결국 LLM에 들어가기 때문이다.

**할 일 칸은 근거에 있는 것만 가리키게 했다.** 처음에는 "릴리스 노트에서 확인" 같은 말이 릴리스 노트가 없는 글에도 붙었다. 원인은 스키마 칸 설명에 예시로 적어 둔 문구였다. 모델이 그 예시를 그대로 따라 쓴 것이다. 예시를 바꾸고, 근거에 없는 문서를 가리키면 검수에서 떨어뜨리도록 했다.

**한글 비율만으로는 언어 검사가 안 됐다.** 요약 한 건에 "하드웨어 가속 मैट릭스 연산"처럼 힌디 문자가 섞여 나왔는데, 한글과 영어만 세는 비율 검사는 100%로 통과시켰다. 지금은 한글·라틴·그리스 문자가 아닌 글자가 있으면(근거 글에 원래 있던 글자는 제외) 검수에서 다시 쓰게 한다.

**소스는 늘리기 전에 재 봤다.** 업계 매체는 글이 많아도 기술 소식 비율이 낮다(30일 48건 중 3건 통과). 그래픽스 쪽 블로그 4곳을 후보로 두고 30일 글 수와 robots 정책을 확인한 뒤 넣었더니, 1차 통과가 18건에서 25건으로 늘었고 그중 15건이 새 소스였다. 글은 많은데 대부분 주제가 다른 NVIDIA 블로그는 뺐다.

**원문 표현의 확신 정도를 유지한다.** 원문이 "appears to"라면 요약도 "\~로 보인다"로 쓰게 했다. 처음에는 이걸 단정형으로 바꿔 쓰는 경우가 있었다.

## 리뷰어용 빠른 확인

리뷰는 Issues의 "피어 리뷰" 템플릿으로 남기면 된다.

**키 없이 볼 수 있는 것**
- 단위 테스트: `pip install -r requirements-dev.txt` 후 `python -m pytest` (27개, LLM·네트워크 없음)
- 실제 실행 결과: [`runs/`](runs/)의 JSON(선별 점수·탈락 이유·요약·검수 판정·보낸 카드), [`archive/`](archive/), [Actions 실행 기록](https://github.com/zslayer-dev/ue-weekly-brief/actions)
- 키 없이 `newsletter.py`를 실행하면 바로 안내 문구를 내고 종료 코드 1로 끝난다.

**숫자로 본 것** (자세한 건 [REPORT.md](REPORT.md) 5·7절)

| 무엇 | 어떻게 쟀나 | 결과 |
|---|---|---|
| 검수가 틀린 요약을 잡는가 | 지어낸 근거 글 + 일부러 틀린 요약 11개(`test_verify.py`) | 11/11 기대대로 |
| 소스를 넓힌 효과 | 같은 날 30일치 선별을 추가 전후로 비교 | 1차 통과 18 → 25건 |
| 다른 언어 문자 검사의 오탐 | 지금까지 남은 실제 요약 14건에 적용 | 오탐 0, 실제 사례 1건 잡음 |

**폭주와 실패에 대한 장치**
- 그래프에 되돌아가는 간선이 없어서 반복이 생기지 않는다. 그래서 `recursion_limit`를 따로 두지 않았다.
- 다시 시도는 모두 1회로 묶었다: 비교 호출, 빠진 라벨 다시 묻기, 한글 비율 미달 다시 쓰기, 검수 불합격 다시 쓰기, Discord 429.
- 타임아웃: HTTP 20초, LLM 60초, Actions 작업 전체 15분.
- 소스 하나가 죽으면 `응답 없음 [...]`만 남기고 계속한다. 선별 LLM이 통째로 실패하면 '소식 없음'으로 보내지 않고 종료 코드 1로 끝난다.

**프롬프트 위치** (`newsletter.py`)
- `CRITERIA`: 선별 기준, `WRITER`: 요약 작성 규칙, `CHECKER`: 검수 기준
- 출력 칸 설명(`Label`, `Draft`, `Verdict`의 `Field(description=...)`)도 프롬프트로 들어간다. 할 일 칸 문제가 여기서 나왔다.

**AI와 만든 과정**: 단계별 결정과 시행착오는 [PRD.md](PRD.md)와 [REPORT.md](REPORT.md) 6·7절에, 고친 이유는 커밋 메시지에 남겼다.

## 실행

```bash
pip install -r requirements.txt

# 필요한 환경 변수: GEMINI_API_KEY (또는 OPENAI_API_KEY), DISCORD_WEBHOOK_URL
python newsletter.py --preview      # 보낼 카드를 터미널에 출력만 함
python newsletter.py 30 --picks     # 최근 30일 기준, 선별 점수와 탈락 이유 출력
DRY_RUN=0 python newsletter.py      # 실제 발송
python -m pytest                    # 단위 테스트 (키 불필요, requirements-dev.txt)
python test_verify.py --flow        # LLM 검수 테스트 (키 필요)
```

Windows PowerShell에서는 `$env:GEMINI_API_KEY="..."`, `$env:DRY_RUN="0"`처럼 환경 변수를 먼저 정한 뒤 실행한다.

기본값이 시험 실행이라 `DRY_RUN=0`을 주지 않으면 Discord로 보내지 않는다. 정기 실행은 GitHub Actions(`.github/workflows/weekly.yml`)로 돌린다.

## 파일

- `newsletter.py`: 에이전트 본체
- `tests/`: 단위 테스트 (숫자·인용 대조, 다른 언어 문자, robots 판정, 라벨 다시 묻기, Discord 한도, 아카이브)
- `test_verify.py`: 일부러 틀린 요약으로 LLM 검수를 확인하는 테스트
- `probe_sources.py`: 소스 후보 조사에 쓴 스크립트
- `REPORT.md`: 과제 보고서 (소스 선정 이유, 선별 기록, 회고)
- `PRD.md`: 요구사항 정리
- `runs/`: 실행 기록
- `archive/`: 보낸 브리핑 모음
- `state/sent.json`: 이미 보낸 글

## 사용한 것

Python 3.12, LangGraph, OpenAI Python SDK(Gemini OpenAI 호환 엔드포인트로 연결), Pydantic, feedparser, GitHub Actions

---

LLM 에이전트 교육 과정의 프로젝트 과제로 만들었다.
