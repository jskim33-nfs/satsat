# 샅샅 — 사진·표까지 읽고 근거로 답하는 멀티모달 AI 자료 비서

**샅샅**(satsat)은 흩어진 업무 자료(HWP·PPT·PDF·스캔본·엑셀·사진)를 AI가 쪽 단위로 미리 읽어 두는 내부망용 AI 검색 시스템입니다.
말로 설명하기만 해도 문서 속 사진·표·그림까지 찾아 요약하고, 근거가 된 **원본 쪽**을 바로 보여 줍니다.
모든 AI는 PC 안에서만 돌고, 자료는 밖으로 나가지 않습니다.

- **용어를 몰라도 찾습니다.** "부탄캔 윗부분이 터지지 않게 낸 홈" 같은 설명으로 전문용어(CRV·RVR)로 쓰인 문서를 찾습니다.
- **그림·사진·표 속 내용도 찾습니다.** VLM이 쪽 이미지를 보고 쓴 설명과, 스캔본을 판독한 글자까지 검색합니다.
- **사진 한 장으로도 찾습니다.** 현장 사진을 올리면 AI가 검색어로 바꿔 같은 모양의 사진이 실린 쪽을 찾습니다.
- **근거 없이 답하지 않습니다.** 답변 문장마다 근거 번호가 붙고, 근거가 없으면 "자료에서 확인되지 않음"이라고 답합니다.

엔진은 분야와 무관합니다. 분야 지식(용어 사전·문서 등급·안내 문구)은 `domains/`의 **도메인 팩**으로 분리돼 있습니다. 첫 적용 분야는 화재·폭발 감정이고, 같은 엔진을 코드 수정 없이 재난 행정 분야에도 적용했습니다.

## 동작

```
자료 폴더 ─▶ 변환(한글·PowerPoint → PDF, 원본과 같은 쪽 번호) ─▶ 쪽 글 추출
          ─▶ 스캔·사진 쪽 OCR(VLM + Windows OCR 교차 확인) ─▶ 그림 설명(VLM) ─▶ 임베딩
          ─▶ 암호화 색인

질문(말·사진) ─▶ 형태소 분석 · 용어 사전 확장 · 표기 보정 · 날짜 해석
             ─▶ 키워드(BM25) + 의미(임베딩) + 파일 이름 검색 ─▶ RRF 결합 ─▶ 재정렬
             ─▶ 근거 기반 답변(문장마다 근거 번호) + 원본 쪽 보기
```

- **문서 처리**
  - 엑셀은 행 단위 "머리글: 값"으로 풀어 표 속 숫자도 검색됩니다.
  - 같은 문서의 여러 판(HWP본·PDF본, 개정판)은 한 묶음으로 정리합니다.
- **답변**
  - 원문 인용과 AI 요약을 구분해 표시합니다.
  - 표 합계 같은 계산은 AI가 아니라 코드가 합니다.
- **갱신**: 매일 정해진 시각에 새로 들어오거나 바뀐 파일만 다시 처리합니다.
- **연동**: 다른 프로그램이 서비스 토큰으로 검색·답변 API를 부를 수 있고, 감사 기록에 실제 요청자가 남습니다. 예: [PREP](https://github.com/jskim33-nfs/prep-deck) — 회의 사전 준비 자료 생성.

## 쓰는 AI (모두 로컬)

| 역할 | 모델 |
|---|---|
| 답변·OCR·그림 설명·사진 검색 | gemma4 31B (Ollama, LLM·VLM 겸용) |
| 의미 검색 | Qwen3-Embedding-4B |
| 재정렬 | bge-reranker-v2-m3 (ONNX) |

외부 LLM 어댑터는 기본으로 꺼져 있습니다(`SATSAT_EXTERNAL_MODELS_ENABLED=false`).

## 보안 설계

자세한 내용은 [docs/SECURITY.md](docs/SECURITY.md)에 있습니다.

- **외부 전송 0**: PC 밖으로 나가는 연결이 0건임을 자동 테스트로 확인합니다.
- **저장 데이터 전부 암호화**
  - DB·쪽 이미지·벡터·캐시까지 SQLCipher·AES-256-GCM으로 암호화합니다. 키는 Windows DPAPI에 둡니다.
  - 데이터 폴더 평문 검사는 자동 테스트와 `cli security-scan`으로 합니다.
- **원본 보호**
  - 원본 폴더는 읽기 전용으로만 엽니다. 원본 파일은 내려받을 수 없습니다.
  - 열람은 렌더링된 쪽 이미지로만 할 수 있고, 이미지에 열람자·시각 워터마크가 찍힙니다.
- **접근 통제**
  - 모든 화면·API는 로그인해야 쓸 수 있습니다(argon2id). 로그인 실패 제한, 세션 만료, 요청 속도 제한이 있습니다.
  - 관리 화면은 관리자만 씁니다.
- **기록**: 검색·열람·로그인 감사 로그를 암호화 DB에 남깁니다. 로그에는 문서 ID·쪽 번호만 남기고 원문은 남기지 않습니다.

## 구성

```
src/satsat/
  convert/  extract/  ingest/   변환·추출·자료 받기
  enrich/                       OCR·그림 설명
  index/  search/  answer/      색인·검색·답변
  models/                       LLM·VLM·임베딩 어댑터 (모델 교체 대비)
  store/  security/             암호화 저장·키·인증 (PREP도 라이브러리로 씀)
  domain/  sources/  web/       도메인 팩 읽기·외부 자료·웹(FastAPI)
domains/      fire-investigation · disaster-admin · _template (새 분야는 복사해서)
eval/         검색·답변 평가 스크립트 (평가셋 원문은 저장소에 없음)
tools/        합성 자료 생성 도구
tests/        자동 테스트
docs/         PRD · ARCHITECTURE · SECURITY · DECISIONS · EVALUATION · TASKS
```

## 설치와 실행 (Windows)

필요한 것은 다음과 같습니다.
- Python 3.11 이상
- GPU PC
- 로컬 Ollama(gemma4 31B 등)
- 문서 변환용 한컴오피스 한글·Microsoft Office

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"           # 재정렬은 ".[dev,rerank]"
copy .env.example .env                                    # 데이터 폴더·원본 폴더·도메인 팩·모델 설정

.venv\Scripts\python -m satsat.cli update                 # 변환·추출 → OCR → 그림 설명 → 임베딩 (이어서 가능)
.venv\Scripts\python -m satsat.cli user add <이름>        # 계정은 미리 발급
.venv\Scripts\python -m satsat.cli serve                  # http://127.0.0.1:8000
```

- `SATSAT_DATA_DIR`는 저장소·원본 폴더 밖이어야 합니다.
- 단계별 명령(`index`·`ocr`·`figures`·`embed`)과 상태 보기(`status`)도 있습니다.
- 다른 프로그램용 서비스 토큰은 `token issue <이름>`으로 발급합니다.
- 매일 자동 갱신·웹 서버 자동 실행 등록 스크립트는 `scripts/`에 있습니다.

## 테스트

```powershell
.venv\Scripts\python -m pytest
.venv\Scripts\ruff check . ; .venv\Scripts\ruff format .
```

자동 테스트는 337개입니다(기능·보안·화면 경로).

## 품질 (자체 평가셋)

| 항목 | 화재 (내부 자료 40문항) | 재난 행정 (138문항) |
|---|---|---|
| 정답 문서가 상위 5개 안에 | 100% | 97.8% (재정렬 적용 99.3%) |
| 정답 쪽이 상위 5개 안에 | 95.8% | — |
| 자료 없는 질문에 지어낸 답 | 0건 | 6문항 중 1건 |
| 사진으로 검색 | 14/14 | 15/16 |

실험마다 기록한 표는 [docs/EVALUATION.md](docs/EVALUATION.md)에 있습니다. 실제 기관 자료와 평가셋 원문은 저장소에 들어 있지 않습니다. 재난 행정 분야는 가상 지역·가상 재난 합성 문서와 공개 자료로 평가했습니다.

## 문서

| 문서 | 내용 |
|---|---|
| [PRD](docs/PRD.md) | 무엇을, 왜 — 기능 목록과 완료 기준 |
| [ARCHITECTURE](docs/ARCHITECTURE.md) | 구조·데이터 모델·인터페이스 |
| [SECURITY](docs/SECURITY.md) | 보안 필수 조건 |
| [DECISIONS](docs/DECISIONS.md) | 기술·설계 결정 기록 (D-번호) |
| [EVALUATION](docs/EVALUATION.md) | 평가 기준과 실험 기록 |
