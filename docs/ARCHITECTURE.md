# ARCHITECTURE: 샅샅(satsat) 시스템 구조

> 무엇을 만드는지는 `PRD.md`, 보안 요구는 `SECURITY.md`를 따른다. 기술 선택의 이유와 변경 이력은 `DECISIONS.md`에 남긴다.
> 표기: **[확정]** 합의된 원칙 · **[권장]** 기본 구현안(검증 후 확정) · **[검증]** 실험으로 결정

---

## 1. 설계 원칙

1. **모듈 분리** — 수집·변환 / 추출 / 색인 / 저장 / 검색 / 추론 / 웹 / 보안을 독립 모듈로 두고 명시적 인터페이스로 연결한다. [확정]
2. **모델 독립** — LLM·VLM·임베딩은 어댑터 뒤에 둔다. 답변 모델을 바꿔도 인덱스는 그대로다. 임베딩 모델을 바꾸면 해당 인덱스만 재구축한다. [확정]
3. **근거 우선** — 모든 결과는 문서 ID + 페이지 번호로 원본까지 추적 가능해야 한다. [확정]
4. **처음부터 암호화** — 디스크에 쓰는 모든 산출물(이미지·캐시 포함)은 암호화 저장 계층을 통한다. [확정]
5. **분산 검색 대비** — 검색은 `SearchProvider` 인터페이스로 추상화한다. 지금은 로컬 provider 하나지만, 나중에 공용 DB provider를 추가해도 검색·UI 코드는 바뀌지 않는다. [확정]
6. **원본 불변** — 원본 폴더는 읽기 전용으로만 접근한다. [확정]
7. **엔진과 도메인 분리** — 엔진은 분야를 모른다. 분야 지식은 도메인 팩(`domains/<팩>/`)으로 주입한다. [확정]

## 2. 전체 구성

```
[원본 폴더 (읽기 전용)]
        │
        ▼
 ingest ─ 탐색·해시·변경 감지·작업 큐(재개 가능)
        │
        ▼
 convert ─ 형식별 → PDF (한글·PowerPoint 자동화 / 대체: LibreOffice) → 페이지 이미지 (pypdfium2)
        │
        ▼
 extract ─ 텍스트·제목 계층·표·캡션·발표자 노트·이미지 / OCR / 사진 참조 파싱
        │
        ▼
 enrich ─ 문서 등급·태그 자동 추출 (기준은 도메인 팩), 개인정보·민감 이미지 표시
        │
        ▼
 index ─ BM25(한국어 형태소) · 텍스트 벡터 · (시각 벡터)
        │
        ▼
 store ─ 암호화 저장 계층 (메타 DB · 벡터 · 이미지 · 캐시)
        ▲
        │
 search ─ SearchProvider(로컬) → 질의 확장(용어 사전) → 다중 검색 → RRF → (재정렬)
        │                                    └─ 외부 소스 매칭 (팩 제공, 예: 리콜)
        ▼
 answer ─ 근거 묶음 → (VLM 페이지 해석) → LLM 답변(문장별 근거) → 근거 검증
        │
        ▼
 web ─ FastAPI + 웹 UI · 로그인 · 감사 로그 · 워터마크
```

## 3. 기술 스택

| 영역 | 선택 | 상태 |
|---|---|---|
| 언어 | Python 3.11+ | [확정] |
| 웹 백엔드 | FastAPI + uvicorn, 세션·계정은 자체 구현(argon2id, 암호화 DB) | [확정] D-19 |
| 웹 프론트 | 정적 HTML/JS (빌드 도구·CDN 없음, CSP 같은 출처만), 복잡해지면 React | [확정] D-19 |
| 문서 → PDF | HWP: 한글 자동화 / PPT: PowerPoint 자동화 (기본) · LibreOffice headless + H2Orestart(대체) | [확정] D-12 |
| PDF 렌더링·텍스트 | pypdfium2 (D-11, PyMuPDF는 AGPL이라 제외) | [확정] |
| 구조 추출 | Docling, python-pptx, HWPX XML 파서, openpyxl/xlrd | [권장] |
| OCR | gemma4:31b(Ollama VLM) 주 판독 + Windows OCR 교차 확인 | [확정] D-20 |
| 그림·도표 설명 | gemma4:31b가 그림 있는 쪽(그림 면적 8% 이상)을 설명 → 검색 조각 `figure`, 화면에 "그림 설명(AI)" | [확정] D-26 |
| 답변 모델 | gemma4:31b (Ollama), 문장별 근거 검증은 코드 | [확정] D-23 |
| 사진으로 검색 | 사진 → gemma4:31b가 검색어 한 줄(사진 속 글자·대상·상태, 분야 안내는 팩 `prompts/photo.md`) → 평소 검색. 사진은 메모리에서만, EXIF 제거 | [확정] D-44 |
| 유사 중복 묶음 | 내용 MinHash + 문서 번호 + 파일 이름·쪽 수 (같은 내용 여러 판을 한 카드로) | [확정] D-25·D-28 |
| 표기 변형 | 한국어 표기 규칙 짝(ㅐ/ㅔ, 쉬/시 …)으로 바꾼 표기가 자료에 있으면 함께 검색 | [확정] D-27 |
| 한국어 형태소 | Kiwi (kiwipiepy) + 필요시 n-gram 보조 | [권장] |
| 키워드 검색 | BM25 (자체 구현 또는 라이브러리) | [권장] |
| 텍스트 임베딩 | Qwen3-Embedding-4B (Ollama) 기본, bge-m3 색인도 유지(비교·대체용) | [확정] D-22 |
| 벡터 저장 | 암호화 저장소의 문서별 행렬 + 메모리 numpy 전수 비교 (Qdrant는 평문 파일이라 제외) | [확정] D-18 |
| 시각 검색 | ColPali / ColQwen 계열 | [검증] Q3 |
| 메타 DB | SQLite + SQLCipher (DB 파일 전체 암호화) | [권장] |
| 파일 암호화 | AES-256-GCM (`cryptography`), 키는 Windows DPAPI/자격 증명 관리자 | [권장] |
| 로컬 모델 서버 | Ollama (루프백 전용, 표준 라이브러리 HTTP) | [확정] D-18 |
| 외부 공개·HTTPS | Tailscale Funnel (이 PC에서 TLS 종료, 포트 개방 없음, `*.ts.net` 무료 주소) | [확정] D-38 |
| 자료 갱신 | `cli update` 매일 밤(작업 스케줄러) + 관리 화면 버튼, 끝나면 웹 서버가 색인을 다시 읽음 | [확정] D-29 |
| 외부 자료(리콜) | 팩 커넥터가 연 단위로 받아 암호화 DB에, 검색 때는 로컬 표기 맞춤만 → 오른쪽 별도 패널 | [확정] D-47 |

## 4. 데이터 모델

```
Document     id, source_path, file_hash, format, title, doc_grade, issuer,
             revision_date, is_current, tags[], status, error, indexed_at,
             pdf_ref, page_count, duplicate_group_id, flags(drm, encrypted, pii, sensitive_image)
Page         id, document_id, page_no, image_ref, text, ocr_confidence, is_scanned,
             speaker_notes, quality_flags
Chunk        id, document_id, page_no, heading_path("문서>3장>3.2"), text,
             bbox?, chunk_type(body|table|caption|notes|sheet_row)
Image        id, document_id, page_no, image_ref, bbox, caption, label("사진 3"),
             image_type(현장사진|현미경|도면|그래프|표캡처|기타), sensitive
ImageRef     chunk_id, image_id, ref_text("사진 3의 ②")
Term         canonical, synonyms[], en[], abbr[], category, note, related[]  ← 용어 사전 (related는 낮은 가중치 확장)
RecallRecord id, source(기관/API), product_name, brand, model_no, company,
             reason, action, announced_at, url, synced_at, raw_json
IndexInfo    index_type, model_name, model_version, built_at, doc_count
AuditLog     ts, user, action(search|view|login|admin), target, ip
```

용어 사전은 사람이 편집하는 `domains/<팩>/glossary/*.yaml`이 원본이고, DB는 그 사본이다. `RecallRecord`는 `fire-investigation` 팩의 외부 소스 레코드이며, 엔진에서는 범용 `ExternalRecord`(source, fields{}, url, synced_at)로 다룬다.

## 5. 처리 파이프라인

1. **탐색·변경 감지** — 경로·크기·mtime으로 1차 비교, 바뀐 것만 SHA-256 계산. 해시가 같으면 재처리하지 않는다.
2. **작업 큐** — 파일 단위 작업을 DB에 기록(pending/running/done/failed). 재시작하면 pending·running부터 이어서 한다.
3. **변환** — 모든 형식 → PDF. 결과는 파일 해시 키로 암호화 캐시. 변환 후 검사: 페이지 수, 빈 페이지 비율, 글꼴 대체 경고 → `quality_flags`.
   - 한글 문서에 '모아 찍기' 등 인쇄 방식이 저장돼 있으면 한컴 PDF 프린터로 인쇄 방식 0(한 쪽씩) 인쇄 — 쪽 번호를 원본과 같게. 쪽 수가 다른 문서는 `cli reconvert --mismatch`로 다시.
4. **추출** — 텍스트는 변환 PDF 텍스트 레이어 기준(쪽 번호 정확, D-15), PDF에 없는 정보는 형식별로 보충, 글자 레이어가 없으면 OCR. PPT 발표자 노트·숨긴 슬라이드 여부 포함. 엑셀은 시트마다 표 요약 조각(파일·시트·열·행 이름) + 한 행 = 한 조각(머리글: 값).
   - OCR(D-20)·그림 설명(D-26)은 쪽 단위로 저장해 이어서 하고, 재추출 뒤에도 조각으로 되살린다. AI가 쓴 수식 표기(LaTeX)는 일반 글자로(→, μ, °).
5. **사진 참조 파싱** — 정규식 + 캡션 위치로 "사진/그림/Fig. N"과 이미지 연결.
6. **보강** — 로컬 LLM으로 문서 등급·태그 추출(배치, GPU 여유 시), 개인정보 패턴 탐지.
7. **색인** — BM25, 텍스트 벡터, (시각 벡터). `IndexInfo`에 모델·버전 기록.
   - 벡터는 조각 글 지문과 함께 저장 → 재추출로 조각 번호만 바뀌면 다시 계산하지 않는다.
   - 유사 중복 묶음(D-25·D-28)은 색인 뒤 전체를 다시 계산(사람이 푼 쌍 제외).

실패한 단계는 사유를 기록하고 다음 파일로 넘어간다. 한 파일 실패가 전체를 멈추지 않는다.

## 6. 검색·답변 흐름

1. 질의 정규화(단위·화학식), 용어 사전으로 확장, 표기 변형(자료에 있는 다른 표기) 추가
2. BM25 · 파일 이름 BM25 · 텍스트 벡터(+표기 바꾼 질의) · (시각 벡터) 검색, 패싯 필터 적용
3. **RRF**로 결합(가중: 키워드 1.0 · 파일 이름 1.0 · 벡터 1.5, D-28) → (재정렬) → 페이지 단위 → 같은 내용 묶음은 한 카드로
4. 병렬로 팩의 외부 소스 매칭 (fire 팩: 리콜 DB의 제품명·브랜드·모델명)
5. 근거 묶음을 LLM에 전달, 문장마다 `[근거 n]` 표기를 요구하는 구조화 출력
6. 근거 검증: 답변의 근거 번호가 실제 전달한 근거에 있는지 확인, 없으면 해당 문장 제거. "원문 인용"은 근거에 글자 그대로 있어야 하고, 거의 같으면 근거 원문으로 바로잡고 아니면 "AI 요약"으로 낮춘다
7. 근거가 기준 미만이면 "자료에서 확인되지 않음"

### 공통 인터페이스 (요지)

```python
class SearchProvider(Protocol):
    name: str  # "local", 나중에 "public"

    def search(self, req: SearchRequest) -> list[SearchHit]: ...


class SearchHit:  # 개인·공용 공통 응답
    (
        doc_id,
        source_db,
        title,
        page_no,
        snippet,
        image_ids,
        rank,
        score,
    )
    access_level, origin_ref


class ChatModel(Protocol):  # local / openai / anthropic 어댑터
    def generate(self, messages, *, images=None, schema=None) -> ModelResult: ...


class Embedder(Protocol):
    model_id: str
    version: str

    def embed_texts(self, texts) -> Vectors: ...
```

외부 어댑터(openai, anthropic)는 `config.external_models.enabled = false`일 때 생성자에서 예외를 던져 실수로도 호출되지 않게 한다.

## 7. 도메인 팩

엔진이 분야와 무관하게 동작하도록, 분야 지식은 모두 팩으로 분리한다. 설정의 `domain_pack` 값으로 사용할 팩을 고른다.

```
domains/
├─ _template/                 새 분야용 빈 팩 (최소 구성 예시)
└─ fire-investigation/
   ├─ pack.yaml               이름·버전·설명·사용할 구성요소
   ├─ glossary/*.yaml         용어 사전 (동의어·영문·약어·단위 정규화)
   ├─ grades.yaml             문서 등급 체계와 표시 순서
   ├─ facets.yaml             패싯 정의 (사고유형·착화원·물질·장비…) + 자동 태깅 프롬프트
   ├─ prompts/                분야별 답변·태깅 프롬프트 보강
   ├─ sources/recall.py       외부 소스 커넥터 (ExternalSource 구현)
   └─ eval/questions.jsonl    평가셋 (git 제외)
```

```python
class ExternalSource(Protocol):  # 팩이 구현, 엔진이 호출
    name: str

    def sync(self, since: datetime | None) -> Iterable[ExternalRecord]: ...
    def match(self, query: ParsedQuery) -> list[ExternalRecord]: ...
```

규칙: 엔진 코드(`src/satsat/`)에 분야 용어·등급·API를 넣지 않는다. `_template` 팩으로 바꿔도 색인·검색·답변이 동작해야 한다(PRD 완료 기준 8).

## 8. 리콜 정보 연계 (`fire-investigation` 팩)

- **방식:** 공공데이터포털 API를 주기적으로(예: 하루 1회, 관리 화면에서 수동 실행 가능) 전량/증분 동기화해 로컬 `RecallRecord`에 저장한다. 검색 시에는 로컬 DB만 조회한다 → 사용자의 질의어가 외부로 나가지 않는다.
- **1차 소스 [P0]:**
  - 산업통상부 국가기술표준원 「제품 안전인증 및 리콜 정보」 — 공산품·전기용품 리콜 (가전 화재 사례의 핵심). **구현됨(D-47)**: 제품안전정보센터 Open API, 커넥터 `domains/fire-investigation/sources/recall_kr.py`
  - 행정안전부 「회수·판매중지정보」 (재난안전데이터 공유플랫폼) — 미구현
- **확장 소스 [P1]:** 자동차 리콜(차량 화재) — **구현됨(D-48)**: 한국교통안전공단 「차종별 리콜대수」 연간 파일(공공데이터포털 15125831, 2012~ 누적)을 받아 쌓음, 커넥터 `recall_car.py`, 별도 패널 '자동차 리콜'. 한국소비자원 「소비자 위해정보」 — 미구현
- **매칭:** 브랜드·제품군·모델명을 정규화(공백·하이픈·대소문자)하고 용어 사전의 제품 동의어(예: 딤채 ↔ 김치냉장고 ↔ 위니아)로 확장.
- **표시:** 내부 문서 결과와 섞지 않고 별도 패널. 출처 기관·공표일·동기화 일시·원문 링크 표시.
- **한계 표시:** 기업 자율 무상수리·부품 교체 캠페인은 공공 리콜 DB에 없을 수 있음을 패널에 안내한다.
- API 키는 `.env`에만 둔다.

## 9. 디렉터리 구조 (권장)

```
satsat/
├─ CLAUDE.md
├─ docs/                 PRD, ARCHITECTURE, SECURITY, TASKS, EVALUATION, DECISIONS
├─ src/satsat/
│  ├─ ingest/  convert/  extract/  enrich/  index/  store/
│  ├─ search/  answer/  models/  sources/(인터페이스)  domain/(팩 로더)  web/  security/
│  ├─ evaluation/        평가 채점 (문서·쪽 Hit@5, MRR)
│  ├─ updates.py         자료 갱신 실행 기록 (D-29)
│  ├─ pipeline.py  cli.py
│  └─ config.py
├─ domains/              도메인 팩 (7절)
├─ eval/                 평가 스크립트(엔진 공통)·결과
├─ tests/
├─ scripts/              설치·운영 스크립트
└─ .env.example
```

색인 결과·캐시·로그는 저장소 밖 경로(설정값)에 둔다. 저장소에는 자료가 절대 들어가지 않는다.

## 10. 실행 모드

| 모드 | 설명 | 이번 버전 |
|---|---|---|
| `full-local` | 이 PC가 색인·검색·추론 전부 수행 | **사용** |
| `cpu-client` | GPU 없는 PC: 텍스트 색인·검색만, 추론은 서버 | 인터페이스만 |
| `server` | 중앙 추론·시각 임베딩·공용 DB | 인터페이스만 |

## 11. 운영

| 일 | 방법 | 근거 |
|---|---|---|
| 자료 갱신 | 매일 02:00 작업 스케줄러 `satsat-update`(`scripts/register_update_task.ps1`) · 관리 화면 '지금 갱신' · `cli update`. 변환·추출 → OCR → 그림 설명 → 임베딩, 바뀐 것만. 한 번에 하나 | D-29 |
| 웹 서버 자동 실행 | 로그인하면 작업 스케줄러 `satsat-web-fire`(8000)·`satsat-web-admin`(8001)이 `scripts/serve_forever.py`로 띄움, 죽으면 다시(Ollama가 늦게 떠도 기다림). Ollama도 1분마다 확인해 꺼져 있으면 다시 켬(자동 업데이트 뒤 안 켜진 일, 업데이트 중엔 안 건드림). 등록 `scripts/register_web_task.ps1 -StartNow`, 지우기 `-Remove`. 공개 주소는 Tailscale Funnel(D-38), Tailscale DNS(MagicDNS)는 끔 — hosts 파일을 고쳐 백신이 경고 | D-38 |
| 검색 반영 | 웹 서버가 1분마다 끝난 갱신을 확인해 색인을 따로 읽어 바꿔 끼움 (재시작 불필요) | D-29 |
| 관리 화면 `/admin` | 관리자만: AI 모델 대기 시간(D-40), 갱신 진행·기록, 자료 현황, 점검 목록(실패·품질 의심·OCR 일치도 낮음, 파일 이름은 이 화면에만), 같은 내용 묶음 빼기·되돌리기, 외부 자료 연계 상태 | — |
| 다시 변환 | `cli reconvert --mismatch | --sha` 후 update | — |
| 표기 변형 사전 후보 | `cli variants` · `scripts/make_variant_sheet.py`(검토용 엑셀) | D-27 |
| 보안 점검 | 자동 테스트 `tests/test_security.py` · 실제 환경 `cli security-scan`(데이터·임시 폴더에서 실제 문서 조각 검색, 출품 전 0건 확인) | SECURITY 7절 |
| 열람 워터마크 | 쪽 이미지에 열람자·시각 (메모리에서, `SATSAT_WATERMARK`) | PRD 4.7 |
| 키 백업 | `python -m satsat.security.keycli backup` → 비밀번호로 잠근 파일을 PC 밖에 보관 | SECURITY 2절 |
