# TASKS: 개발 계획과 진행 상태

> 이 파일만 진행 상태를 기록한다. PRD는 요구사항이 바뀔 때만 수정한다.
> 규칙: 한 번에 한 작업 · 끝나면 체크하고 날짜·메모 · 막히면 `막힘:` 표시 후 사유

---

## Phase 0 — 준비 (착수 1~2일)

- [x] PC 환경 확인: OS, Python, CUDA/드라이버, 한컴오피스 설치 여부, LibreOffice 설치 (2026-11-24)
  - OS: Windows 11 Pro for Workstations 10.0.26300 (64비트) → Q7 Windows 확정
  - Python 3.11.9 (기본 `python`), 3.14도 설치돼 있으나 사용 안 함
  - GPU: RTX 5090 32GB, 드라이버 610.88, CUDA 13.x (nvcc 13.2)
  - 한컴오피스 2020 (Hwp.exe 11.0.0.2129), `HWPFrame.HwpObject` COM 등록됨 → Q1 한글 자동화 후보 사용 가능
  - LibreOffice **미설치** (Q1 비교·PPT/엑셀 변환에 필요 — 설치 필요)
  - MS PowerPoint(Office16) 설치됨 — PPT 변환 대안 후보
  - Ollama 0.40.16 설치, 모델: gemma4:31b, gemma3:4b
  - WSL2(docker-desktop) 동작 중 · git 2.53 · Tesseract 미설치
  - 디스크 여유: E: 1.8TB, C: 1.2TB · E: BitLocker 상태는 관리자 권한 필요로 미확인
- [x] 저장소 골격 생성 (`ARCHITECTURE.md` 9절 구조), `.gitignore`, `.env.example`, 테스트 실행 확인 (2026-11-24)
  - `.venv`(Python 3.11) + `pip install -e ".[dev]"`, 런타임 의존성 0개 · 개발 의존성 pytest·ruff
  - `config.py`: 외부 모델 기본 비활성, 데이터 폴더가 저장소·원본 폴더와 겹치면 거부
  - `.gitignore`: 비밀값·색인·로그·평가셋 원문·문서/이미지 파일 차단 (자동 테스트로 확인)
  - pytest 35 passed, ruff 통과
- [x] 샘플 자료 선정: 형식별 10건 이상 (구형 hwp·ppt 포함), 별도 샘플 폴더 (2026-11-24)
  - 위치: `E:\satsat-samples\` (저장소·데이터 폴더 밖, git 제외)
  - `참고자료\` 1,116개·9.3GB: pdf 430 · hwpx 353 · hwp 180 · pptx 46 · ppt 25 · png 41 · jpg 23 · 미지원(avi·wmv·exe·bmp) 18
  - `합성_엑셀\` 12개(xlsx 8 · xls 4): 실제 엑셀 자료가 없어 `scripts/make_synthetic_excel.ps1`로 생성 (Excel COM, 가상 기관·인물·제품)
    - 시험 요소: 다중 시트, 2단 병합 헤더, 한 시트 내 복수 표, 수식, 차트, 숨김 시트, 가짜 PII 패턴(010-0000-xxxx, example.com)
    - xls가 10건 미만 — 추출 시험에 부족하면 스크립트 확장
- [x] **구형 HWP·PPT 렌더링 품질 테스트** → Q1 결정, `DECISIONS.md` 기록 (2026-11-24, D-12)
  - hwp: 한컴 15/15 쪽수 일치 · LibreOffice+H2Orestart 0/15(+27%) · ppt: PowerPoint·LibreOffice 15/15
  - 요약: `docs/experiments/Q1_렌더링비교.md` · 썸네일 보고서: `E:\satsat-data\work\q1
eport.html` (발표 후 `q1_render_test.py clean`으로 삭제)
  - 남음: 글꼴 깨짐 육안 점검(사용자)
- [x] **평가셋 30문항 작성** (2026-11-26) — 39문항(사용자 32 + 합성 엑셀 7: q033~q039, Claude 작성). 양식: `domains/fire-investigation/eval/평가셋_작성양식.xlsx` (`scripts/make_eval_template.ps1`, git 제외) → 받으면 questions.jsonl 변환
- [x] 기존 검색기로 평가셋 기준선 측정 (2026-11-26, `eval/baseline_legacy.py`)
  - HWP 정답 10문항 문서 Hit@5: 기존 30.0% · 신규(Qwen3 결합) 90.0%, 신규만 찾음 6 · 기존만 찾음 0 → PRD 완료 기준 5의 비교 조건 충족. 전체 목표치는 미정
  - 기존만 찾았던 q023(DPF↔매연저감장치)은 용어 사전 보완으로 해결
  - [x] 코드 분석 (2026-11-24): TF-IDF 아님 → 후기판 기본 검색(n-gram AND 필터 + Kiwi BM25S)을 기준선으로. `docs/experiments/기존검색기_분석.md`
  - 위치: `E:\안전과 SOP\SOP_ai\SOP-VSCode-handoff\`(후기판), `E:\안전과 SOP\SOP 검색 프로그램\`(초기판)
- [ ] 공공데이터포털 리콜 API 활용신청 (국표원 리콜, 행안부 회수·판매중지) → Q6
- [x] 용어 사전 초안 50개 (`domains/fire-investigation/glossary/`) (2026-11-24)
  - 74개 / 5파일(전기 17·배터리 15·가스폭발 14·조사일반 21·제품 7), 작성 규칙 `glossary/README.md`
  - `status: draft` — RVR·CRV·파열방지 안전장치·딤채·개인형 이동장치는 사용자 검토 반영(`reviewed: true`), 나머지 검토 대기
  - 2026-11-26 `basic_words.yaml` 추가: 부품 낱말 한영·외래어 표기(배터리=battery=전지, 밸브=벨브=valve, 콘덴서=커패시터=capacitor …), 표기 흔들림(메커니즘/매커니즘)
    - 짧은 한국어 표기는 긴 낱말 안에서도 잡힌다('메탄올'⊃'메탄') → 긴 쪽을 별도 용어로 둔다
- [x] 이표기(표기 변이) 정리 방안 (D-27, 2026-11-27) — `search/variants.py`
  - 검색: 질의 낱말의 한 음절을 표기 규칙(ㅐ/ㅔ, 쉬/시, 세/시, 캐/커, ㅅ/ㅆ, 쥬/주 …)으로 바꾼 표기가 자료에 있으면 함께 찾음. 키워드 + 의미 검색(바꾼 질의로 한 번 더, 가중 0.5)
  - 사전 후보: `cli variants` — 자료 안의 표기 짝(횟수) 목록, 사전에 없는 것만. 맞는 짝만 사람이 사전에
  - 전후 구분: 검색 요청 `variants` 옵션, 평가 구성 `no-variants`, 표기 흔들림 질문 세트 `run_eval.py --respell`
  - [x] 후보 28쌍 사용자 검토 → 사전 반영 (2026-11-27, `basic_words.yaml` 표기 변형·차량 모델 24용어, 트래킹·플래시오버에 표기 추가). 검토 양식: `scripts/make_variant_sheet.py`

## Week 1 — 텍스트 기반 검색 완성

- [x] 암호화 저장 계층 (`store/`, `security/`) — 이후 모든 모듈이 이것만 사용 (2026-11-24, D-13)
  - `Storage` 진입점: BlobStore(AES-256-GCM, ID↔파일 AAD 결합, 무작위/HMAC ID), SQLCipher DB(temp_store=MEMORY), EFS 평문 작업 폴더(자동 삭제·잔여물 정리), 키 표식
  - 키: Windows 자격 증명 관리자 + HKDF 용도별 파생, 비밀번호 백업 `python -m satsat.security.keycli init|backup|restore`
  - 테스트 22개: 평문 미검출(UTF-8/16/CP949), 변조·바꿔치기·키 불일치 감지, 경로 조작 ID 거부, 작업 폴더 삭제
  - 남음: 대용량 파일 스트리밍 암호화(현재 메모리 일괄), 사용자 PC에서 `keycli init` + `backup` 1회
- [x] 도메인 팩 로더 + `_template` 팩 + `fire-investigation` 팩 골격 (2026-11-24)
  - `satsat.domain.load_pack/load_configured_pack` → `DomainPack`(용어 사전·등급·패싯·프롬프트·소스 목록·평가셋 경로), 오류는 파일·항목 단위 `PackError`
  - `_template`: 용어 0·범용 등급 3·패싯 없음 / `fire-investigation`: PRD 등급 7단계, 패싯(사고유형·착화원·물질·장비)
  - PRD 완료 기준 8 자동 테스트: 화재 팩 용어가 엔진 코드에 있으면 실패 (일반어 허용 목록: 어댑터)
  - 의존성(승인): PyYAML
- [x] ingest: 폴더 탐색, 해시, 변경 감지, 재개 가능한 작업 큐 (2026-11-24)
  - `formats`(시그니처·ZIP 구조 판별, 확장자 불일치·암호 의심 표시) · `scanner` · `catalog.sync`(신규·변경·삭제·이동·중복) · `queue`(claim/done/failed, recover, 3회 재시도, PermanentError)
  - PRD 완료 기준 3·4 자동 테스트, 원본 폴더 불변 테스트 (ingest 테스트 30개)
  - 실제 샘플 스모크: 1,110개 등록 38.7초, 중복 207개(19%), 판별 실패 0, 변경 없는 재동기화 0.03초·해시 0건
- [x] convert: 형식별 → PDF → 페이지 이미지, 품질 검사, 실패 목록 (2026-11-25, D-14)
  - `office`(한글·PowerPoint·Excel COM, 하위 프로세스+시간 제한) · `libreoffice`(대체, H2Orestart 프로필 템플릿) · `render`(150 DPI WebP+썸네일, 빈 페이지·글자 수) · `pipeline`(변환기 순서, 쪽수 상식 검사, 내용 해시 캐시, `list_failures`·`list_quality_issues`)
  - 테스트 16개(+실제 PowerPoint·Excel 선택 실행 `SATSAT_TEST_OFFICE=1`): 대체 경로 표시, 암호 문서 다른 변환기 시도 안 함, 쓰레기 PDF 거부, 저장소 평문 서명 미검출, 작업 폴더 삭제, 원본 불변
  - 의존성(승인): Pillow
  - 실제 샘플 스모크 42건(형식별 크기 분산 추출): 전부 성공, 1,080쪽, 쪽수 불일치 0, 기본 변환기 실패 0. 평균 hwp 7.1초·hwpx 6.0초·ppt 31.7초(최대 125.6초)·pptx 10.2초·xls/xlsx 9~14초·pdf 2.1초. 저장 쪽당 약 320KB(PDF 포함). LibreOffice 대체 경로(hwp 2건)도 동작
  - 남음: 고아 렌디션 정리(삭제된 파일의 blob), 대용량 PDF 스트리밍
- [x] extract: 페이지 원문·제목 경로·캡션·발표자 노트·청크 (2026-11-25, D-15)
  - 본문은 변환 PDF 텍스트 레이어(쪽 번호 정확). 검증: 한컴 PDF가 한글 본문 2-gram의 99% 포함
  - 제목: PDF 책갈피 → 없으면 글자 크기 단계 + 번호 형식(제N장·Ⅰ.) + 본문 크기 "1. 2. 3." 연속 번호(하위 목록 제외)
  - 머리말·꼬리말·쪽 번호 제거, 캡션(사진·그림·표·Fig.) 별도 청크, PowerPoint 제목·노트·숨김 여부는 변환 시 COM으로 받아 암호화 저장(ppt 포함)
  - 글자 레이어 없음·깨짐 페이지 `needs_ocr` 표시. 파이프라인 핸들러 `satsat.pipeline.make_handler`(변환 → 추출)
  - 실제 샘플 스모크 29건: 실패 0, hwp 제목 경로 문서당 1.3 → 5~9개(번호 규칙 추가 후), pptx 이미지 슬라이드 23쪽 OCR 대상
- [x] extract: OCR + 신뢰도 (2026-11-26, D-20)
  - 후보 비교 `eval/ocr_compare.py`(글자 레이어 있는 실제 쪽을 이미지로 렌더링해 채점, 정답지 불필요) → gemma4:31b 채택, Windows OCR은 교차 확인
  - `python -m satsat.cli ocr [--limit N] [--no-check]`: `needs_ocr` 쪽만, 쪽 단위 저장·이어서 처리, 문서마다 OCR 청크·키워드 토큰 반영. 벡터는 `embed` 재실행
  - `page_ocr`: 판독 결과·교차 확인 결과·일치도·표시(`ocr_low_agreement`·`ocr_check_failed`·`ocr_repeat_trimmed`), `status`에 판독/대상/일치도 낮음 건수
  - 웹: 결과 카드 "OCR(AI 판독)" 표시, 원본 확인 화면에서 원문과 다른 칸 + 일치도
  - 테스트 8개(가짜 엔진): 대상 선정, 200 DPI 재렌더링, 교차 확인 실패·불일치 표시, 중단 후 이어 하기, 연속 실패 시 멈춤, 재추출 후 복원, 검색·화면 구분
  - 실측: 대상 1,084쪽(133건, pptx 466·pdf 279·ppt 273·이미지 64), 쪽당 약 4초
  - 전체 실행(2026-11-26): 1,084쪽 54분, 실패 0, OCR 청크 1,317개 → 바뀐 133건 재임베딩(bge-m3 1분 14초·qwen3 1분 52초)
  - 일치도 기준 조정: 50자 미만 쪽(708쪽)은 표시 안 함 → 일치도 낮음 500 → 102쪽. 교차 확인 일시 실패(52쪽) → 재시도 + 다음 실행 때 재확인(`refresh_checks`), 0쪽
- [x] extract: 그림·도표 설명 (VLM, D-26 · 9,626쪽) — 사진 문항 5개로 효과 확인 (문서 Hit@5 60% → 100%, 평가 구성 `no-figures`와 비교) — 사진·그래프·도면이 "무엇을 보여 주는지" 짧은 설명을 검색 대상에 추가 (PRD 시나리오 2·3)
  - 2026-11-26 구현: `satsat.extract.figures`, `cli figures`(이어서 하기). 대상 = 그림이 쪽의 8% 이상(3% 미만 아이콘·85% 초과 배경 제외), 유사 중복은 대표만 → 약 9,700쪽. gemma4:31b 쪽당 약 2초
  - 진행 중: 전체 판독 → embed(두 모델) → 평가·서버 재시작
  - 원문이 아닌 AI 설명 → 화면에 "AI 설명"으로 구분, 답변의 원문 인용 근거로 쓰지 않음 (PRD 4.3)
  - 대상 선정(그림이 있는 쪽·이미지 파일), 설명 프롬프트, 이미지 종류(`image_type`) 분류 여부, 소요 시간 추정 → 평가셋 그림 질문으로 효과 확인
- [x] extract: 엑셀 시트·표 영역 분할 [P1] (2026-11-26) — 변환 때 셀 값 sidecar, 한 행 = 한 청크 `시트 > 표 제목` + `머리글: 값`. 엑셀 문항 57.1% → 71.4%, 전체 85.3% → 88.2%
  - 남음: q034(메탄올 — 1쪽 물질명·2쪽 값 분리는 해결됐으나 SOP가 더 위), q039(월별 통계: 머리글이 여러 줄), 세로 쪽 나눔(열 묶음)의 쪽 번호
  - 근거(2026-11-26 평가): 엑셀 문항 7개 중 3개를 모든 구성에서 놓침. 인쇄 PDF로 열이 쪽마다 갈리고(물질명은 1쪽, 값은 2쪽), 쪽마다 반복되는 머리글 행이 머리말로 지워지고, 표 한 쪽이 청크 하나라 행 단위 질의가 묻힘
- [x] index: Kiwi + BM25 (2026-11-25, D-16)
  - `KoreanTokenizer`: 내용 형태소 + 원문에서 붙어 있는 명사의 복합어 조각(띄어쓰기 차이 흡수), 용어 사전 미사용(분야 독립)
  - `Bm25Index`(순수 Python, 가중 질의·문서 필터, OR 검색) · 청크 색인(제목 경로+본문) + 파일 이름 색인 분리
  - 토큰은 암호화 DB에 캐시(분석기 버전 기록, 청크 삭제 시 함께 삭제), 살아 있는 문서만 색인, `index_info` 기록
  - 테스트 12개: 참조 구현과 점수 일치, AND 아님, 증분 분석(새 파일 청크만), 삭제 문서 제외
  - 스모크(실제 41건·1,293청크): 분석 186k자/초, 색인 생성 0.03초, 검색 중앙값 0.3ms
  - 의존성(승인): kiwipiepy (LGPL-3.0, 기관 배포 전 라이선스 확인)
- [x] 모델 어댑터: Embedder / ChatModel (local 구현, openai·anthropic 비활성 스텁) (2026-11-25, D-18)
  - `OllamaClient`: 루프백 주소만 허용, 시스템 프록시 무시, 오류에 입력 원문 없음 · `OllamaEmbedder`(질의 지시문·배치·L2 정규화·모델 다이제스트=버전) · `OllamaChat`(이미지·JSON 스키마)
  - `OpenAIChat`·`AnthropicChat`: 설정이 꺼져 있으면 생성자에서 예외, 켜도 호출 미구현(PRD 7절)
  - 테스트: 가짜 Ollama 서버, 루프백 외 연결 0건(PRD 완료 기준 11)
- [x] index: 텍스트 임베딩 — 색인·검색 구현 (2026-11-25, D-18). 후보 비교는 평가셋 작성 후
  - 후보: bge-m3(1024차원) · qwen3-embedding:4b(2560차원), Ollama. KURE-v3는 2단계(torch 승인 후)
  - 문서별 float16 행렬을 암호화 저장소에, 모델 버전·청크 서명으로 증분, 검색은 numpy 내적 → RRF 세 번째 목록
  - `python -m satsat.cli embed --model <키>` · 평가 구성 `bm25` / `bm25+dict` / `vector` / `default`(하이브리드)
  - 실측(문서 150건·청크 5.7천): bge-m3 1분 49초, qwen3-4b 2분 28초(165건), 하이브리드 검색 중앙값 30ms
  - [x] 재추출 뒤 전체 재임베딩 낭비 해결 (2026-11-27): 벡터 묶음에 청크 글 지문(blake2b 16바이트)을 함께 저장, id가 바뀌어도 글이 같은 청크는 예전 벡터를 다시 씀. 903건 전체 재추출 뒤 qwen3 임베딩 14분 24초 → 24초(새로 계산 0 · 다시 씀 41,815). 지문 없는 예전 묶음은 모델 없이 지문만 채움(18초). 평가 결과 동일
  - bge-m3는 필요할 때만 갱신 (D-22 보완) — 다음 갱신 때 청크가 바뀌었으면 한 번은 전체 계산
- [x] search: SearchProvider(local), 용어 사전 확장, RRF (2026-11-25, D-17)
  - `QueryExpander`: 사전 표기 찾기(공백 무시, 영문 낱말 경계, 긴 표기 우선) → 같은 뜻 0.6·관련어 0.3 가중 토큰(최댓값)
  - `rrf()`: 순위만 사용, 목록별 가중치 · `LocalSearchProvider`: 본문 쪽 순위 + 파일 이름 순위 → RRF → `SearchHit`(쪽·발췌·이미지 ID)
  - 테스트 11개: 다른 표기로 쪽 찾기, 파일 이름만 맞은 문서, 쪽 중복 없음, 문서 필터, 영문 약어 오탐 방지
  - 운영 명령 `python -m satsat.cli index|status` (전체 색인 실행·재개, 숫자만 출력)
- [x] `eval/run_eval.py` 작성 (2026-11-25) — 실험표 기록은 평가셋 작성 후
  - `import_questions.py`: 작성 양식 xlsx → questions.jsonl (표준 라이브러리로 xlsx 읽기, 의존성·Excel 불필요)
  - 정답 경로 → 문서 ID(경로 일치, 없으면 끝부분 유일 일치), 미색인·실패 파일은 따로 보고
  - 문서 R@5 · 쪽 R@5 · MRR@10 전체·유형별, 구성 `default`/`bm25` 비교, 결과에는 id·숫자만
  - 테스트 13개
- [ ] 외부 소스 인터페이스 + `fire-investigation` 팩의 리콜 API 동기화·로컬 매칭
- [x] web: 최소 검색 화면 + 원본 페이지 보기 (로그인 포함) (2026-11-25, D-19)
  - 기본 거부 미들웨어(로그인 화면·로그인 API·정적 파일만 공개), 세션 쿠키 HttpOnly·Secure·SameSite=Strict, 상태 변경 요청 X-Satsat 헤더(CSRF)
  - 계정 `cli user add|passwd|disable|enable|list` (argon2id, 12자 이상), 유휴 30분·최대 8시간, 계정·IP 5회 실패 시 15분 잠금
  - 검색(키워드+의미 / 키워드만, 용어 사전 확장 표시), 원본 확인(페이지 이미지·확대·앞뒤 쪽·쪽 텍스트·발표자 노트), 외부 모델 꺼짐 표시
  - 이미지는 등록된 페이지 이미지·썸네일만 메모리 복호화(변환 PDF 등 다른 저장물 불가), 원본 다운로드 경로 없음, 속도 제한, 감사 로그(로그인·검색·열람)
  - `cli serve`: 기본 127.0.0.1, 외부 주소는 TLS 인증서 필수, 콘솔 접속 기록 끔
  - 테스트 16개: 모든 경로 비로그인 차단(PRD 완료 기준 10), 잠금, 세션 만료, CSRF, PDF ID로 이미지 요청 거부, 감사 로그
  - 의존성(승인): fastapi·uvicorn·argon2-cffi, 개발용 httpx (fastapi가 opentelemetry-api를 함께 설치 — 내보내기 없음)

**Week 1 완료 조건:** PRD 완료 기준 1·3·4·7·8·10 통과, 평가셋에서 기준선보다 문서 Hit@5 상승 (D-21)

## Week 2 — 멀티모달·답변·공개 준비

- [x] 로컬 LLM 후보 비교 → Q2 결정 (2026-11-26, D-23: gemma4:31b)
- [x] answer: 근거 기반 답변, 문장별 근거, 근거 검증, "확인되지 않음" 처리 (2026-11-26)
  - `satsat.answer`: 검색 상위 20쪽 → 근거 8쪽(문서당 3쪽, 쪽당 1,200자) → JSON 스키마 출력 → 코드가 검증
  - `/api/answer` + 검색 화면 답변 칸 (원문 인용/AI 요약 구분, 근거 번호 → 원본 페이지), `eval/run_answer_eval.py`
  - 평가(39문항): 환각률 0% (자료 없음 5/5 "확인되지 않음" → PRD 완료 기준 6), 답변율 91.2%, 근거 정확도 67.7%(정답 목록 불완전 감안), 중앙값 24.6초
  - 남음: 원문 인용은 모델이 거의 글자 그대로 옮기지 않아 대부분 AI 요약으로 낮춰짐 → 근거 문장을 코드가 찾아 붙이는 방식 검토. 화면 육안 확인(사용자)
- [ ] 시각 검색(ColPali 계열) 색인 + 평가 → Q3 결정
- [ ] 로컬 VLM으로 상위 후보 페이지 해석 [P1]
- [ ] 사진 참조 ↔ 이미지 연결 [P1]
- [ ] enrich: 문서 등급·태그 자동 추출, 패싯 필터 [P1]
- [x] 유사 중복 묶음 [P1] (2026-11-26, D-25) — `satsat.index.neardup`, `cli dups`(보기·`--split`으로 풀기), index·ocr 뒤 자동 갱신
  - 실측: 문서 868개 중 163묶음(338건). 번호가 섞인 묶음 0. 평가 MRR@10 0.634 → 0.690 (Hit@5 그대로)
  - 남음: 관리 화면에서 묶음 확인·풀기 (지금은 명령줄)
- [x] 웹 UI를 ② 검색엔진형(D-24)으로 다시 입히기 (2026-11-26) — 첫 화면(로고·예시 질문·자료 수), 결과(답변 → 결과 + 최근 검색), 원본(쪽 띠·근거 안내), 로그인
  - 새 API: `/api/history`(본인 검색어만), `/api/page`의 `strip`(앞뒤 쪽 썸네일), `/api/me`의 `examples`(팩 `pack.yaml` examples)
  - 남음: 필터 칩(태깅 [P1] 후), 리콜 패널(리콜 API 후), 관리 화면(별도 과제)
  - 2026-11-26 보완: 결과를 문서 단위로 묶고 맞은 쪽은 썸네일 띠로 고름, 답변 옆에 대표 근거 쪽(가장 많이 인용된 근거) 크게, 돌아올 때 검색 결과도 서버 메모리 10분 보관(재검색·감사 로그 중복 없음), 로고 꼬리말 "이 찾아드려요", 결과·최근 검색을 흰 판으로, 외부 모델 표시 문구 "자료 외부 전송 없음"
- [x] 원본 화면 개선 (사용자 요청 2026-11-26): 오른쪽 "원문 추출" 대신 실질적으로 도움이 되는 내용(예: 답변에서 이 쪽을 근거로 쓴 문장, 이 문서의 다른 맞은 쪽, 그림·캡션, 문서 정보)으로. 페이지 이미지는 창 크기에 맞추되 너무 작아지지 않게 최소 크기
  - 오른쪽 칸: 답변에서 이 쪽을 인용한 문장(보관된 답변에서만, 새로 만들지 않음) · 검색어와 맞는 줄(강조) · 그림 설명(AI) · OCR · 이 문서에서 검색에 걸린 쪽 썸네일 · 발표자 노트 · 문서 정보(파일·형식·쪽 수·다른 판). 뽑은 글 전체는 접어 둠
  - 이미지: 창에 맞춤(쪽 전체가 보이게), 하한 폭 560px, 확대 단계·"맞춤" 버튼. 원본 화면은 바깥 스크롤 없이 창 높이를 채움
  - `/api/page`에 `q`·`hits` 인자와 `figure`·`matches`·`cited`·`hit_pages`·`doc` 추가
- [ ] 설정 화면 — 검색 방식(키워드+의미 / 키워드만) 등 사용자 옵션. 지금은 키워드+의미 고정 (API의 mode 인자는 남겨 둠)
- [x] 원본 보고 돌아올 때 답변을 다시 만들지 않기 (2026-11-26): 서버 메모리 보관 10분(사용자·질문·방식 단위, 디스크에 안 씀), 스크롤 위치 복원, 답변 글씨 확대
- [ ] 관리 화면: 진행률, 실패 목록, 리콜 동기화 상태
- [ ] 보안 점검 항목 전부 (`SECURITY.md` 7절)
- [ ] HTTPS·도메인·리버스 프록시 설정, 계정 발급
- [ ] 워터마크·민감 이미지 흐림·피드백 버튼 [P1]

**Week 2 완료 조건:** PRD 완료 기준 1~12 전부 통과

## 이후 (P2)

- [ ] 근거 영역 강조(bbox), Agent 기반 재검색, 추가 형식(DOCX 등)
- [ ] cpu-client / server 실행 모드, 공용 DB provider

## 메모·막힘

(작업 중 발견한 사항을 날짜와 함께 기록)

- 2026-11-24: 한글 자동화 승인 창 제거 — 한컴 공식 보안 모듈(`FilePathCheckerModuleExample.dll`, developer.hancom.com → hancom-io/devcenter-archive)을 `%LOCALAPPDATA%\satsat\hwp-automation`에 두고 `HKCU\Software\HNC\HwpAutomation\Modules`에 사용자가 직접 등록. 코드: `RegisterModule("FilePathCheckDLL", "FilePathCheckerModuleExample")`. 새 PC 설치 시 같은 절차 필요 (설치 스크립트화 예정)
- 2026-11-24: 디스크 암호화 드라이브가 없어 EFS 대체 — `E:\satsat-data\work`(변환용 평문 작업 폴더)에 `cipher /e` 적용, EFS 인증서는 PC 밖(USB)에 백업 완료
- 2026-11-24: 샘플이 처음에 데이터 폴더(`E:\satsat-data`) 안에 있어 `E:\satsat-samples`로 이동 — 원본과 데이터 폴더는 겹치면 안 됨(config에서 거부)
- 2026-11-24: 골격 작업 항목의 "8절 구조"를 9절로 수정함
