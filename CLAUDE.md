# 프로젝트: 샅샅 (satsat) — 비정형 자료 멀티모달 검색 엔진

어떤 분야든 흩어진 비정형 자료(HWP·PPT·PDF·엑셀·이미지)를 DB화하고, 근거를 원본까지 추적하는 검색을 제공하는 **범용 엔진**이다.
첫 적용 분야는 화재·폭발·재난 조사이며, 분야별 지식은 `domains/` 아래 **도메인 팩**으로 분리한다.
이 시스템은 "검색 잘하는 챗봇"이 아니라 자료를 샅샅이 찾아 근거로 연결하는 검색 인프라다.

## 참조 문서
- 요구사항·완료 기준: @docs/PRD.md
- 구조·데이터 모델·인터페이스: @docs/ARCHITECTURE.md
- 보안 필수 조건: @docs/SECURITY.md
- 진행 상태: docs/TASKS.md · 평가: docs/EVALUATION.md · 결정 기록: docs/DECISIONS.md

## 명령어 (Windows, 저장소 루트에서 `.venv` 사용)
- 가상환경: `py -3.11 -m venv .venv` → 설치: `.venv\Scripts\python -m pip install -e ".[dev]"`
- 테스트: `.venv\Scripts\python -m pytest` ← 기능을 끝내면 반드시 실행
- 린트/포맷: `.venv\Scripts\ruff check . && .venv\Scripts\ruff format .`
- 평가: `.venv\Scripts\python eval/run_eval.py --config default` (Week 1 작성 예정)
- 서버: `.venv\Scripts\uvicorn satsat.web.app:app --reload` (web 작업 후)
- 설정: `.env.example` 참고, `SATSAT_DATA_DIR`는 저장소·원본 밖이어야 함

## 기술 규칙
- Python 3.11+, 타입 힌트 필수. 모듈 경계는 `src/satsat/` 하위 패키지를 따른다.
- 엔진(`src/satsat/`)에 특정 분야 용어·규칙·외부 API를 하드코딩하지 않는다. 분야 특화 요소는 `domains/<팩>/`에 두고 엔진은 인터페이스로만 읽는다. (다른 분야로 확장 대비)
- 디스크 쓰기는 반드시 `store/` 암호화 계층을 통한다. (보안: 이미지·캐시까지 평문 금지)
- 원본 폴더는 읽기 전용. 원본 옆에 파일을 만들지 않는다. (증거 무결성)
- LLM·VLM·임베딩 호출은 `models/` 어댑터만 사용한다. (모델 교체 대비)
- 외부 LLM 어댑터는 기본 비활성. 활성화 코드를 기본값으로 넣지 않는다. (자료 외부 전송 방지)
- 검색 결과 결합은 RRF. 서로 다른 모델의 점수를 직접 비교하지 않는다. (척도가 다름)
- 한국어 키워드 검색은 Kiwi 형태소 분석을 거친다. (복합 전문용어 분해)
- 로그에는 문서 ID·페이지 번호만. 원문·추출 텍스트·프롬프트 전문 금지.
- 새 의존성 추가 전 이유를 설명하고 승인받는다. (내부망 배포·라이선스 확인 필요)

## 작업 방식
- 한 번에 TASKS.md의 작업 하나만 구현한다.
- 코드를 고치기 전에 계획을 먼저 설명한다.
- 기능마다 테스트를 함께 작성한다. PRD 완료 기준은 가능한 한 자동 테스트로 만든다.
- 검색 품질에 영향을 주는 변경 후에는 평가를 돌리고 EVALUATION.md 실험표에 한 줄 추가한다.
- 작업이 끝나면 TASKS.md를 체크하고, 기술 선택을 했다면 DECISIONS.md에 기록한다.
- 확실하지 않은 요구사항은 추측하지 말고 질문한다.

## 금지 사항
- 실제 기관 자료·개인정보를 코드, 테스트 픽스처, 커밋, 로그에 넣지 않는다. 테스트는 합성 자료로 한다.
- `.env`, 키, 색인 데이터, 평가셋 원문을 git에 추가하지 않는다.
- DRM·암호 문서를 우회하지 않는다.
- 근거 없는 내용을 일반 지식으로 채우는 답변 로직을 만들지 않는다.
- 화면 문구·주석·커밋 메시지는 한국어로 쓴다. (코드 식별자는 영어)

## 자주 틀리는 것 (발견할 때마다 한 줄 추가)
- 경로 포함 검사를 문자열 접두사로 하지 말 것: `E:\SATSAT`은 `E:\satsat-samples`의 접두사(대소문자 무시). 구분자까지 붙여 비교하거나 `Path.parents` 사용
- 한글 자동화 모듈 이름은 `FilePathCheckerModuleExample` (레지스트리 값 이름과 같아야 함). 다르면 승인 창이 떠서 자동 변환이 멈춤
- PowerPoint `ExportAsFixedFormat`은 pywin32 late binding에서 TypeError → `SaveAs(path, 32)` 사용 (숨긴 슬라이드는 메모리에서 해제 후 저장)
- LibreOffice는 H2Orestart(+Java) 없이 .hwp를 열면 오류 없이 바이너리를 텍스트로 찍은 수천 쪽 PDF를 만든다 → 변환 결과는 반드시 쪽수 상식 검사
- 확장자가 `.hwpx`여도 실제로는 바이너리 HWP일 수 있다 → 형식 판별은 파일 시그니처(PK=HWPX, D0CF11E0=HWP)로
- 무작위 16진수 ID에 대한 "부분 문자열 없음" 테스트는 a~f 글자로 하면 우연히 실패한다 (g~z 글자 사용)
- PowerShell 5.1 스크립트(.ps1)에 한글이 있으면 UTF-8 **BOM**으로 저장해야 깨지지 않음
- Excel `Workbooks.Open`에 위치 인자로 `None`을 넘기면 COM 오류 → 이름 인자(`Filename=`, `ReadOnly=` …)만 사용
- COM 객체 참조를 `Quit()` 뒤까지 들고 있으면 해제 시 `0x80010108`(RPC_E_DISCONNECTED) → Quit 전에 `del`
- `with conn:` 블록 안에서 예외를 던지면 그 블록의 쓰기(실패 기록·감사 로그)가 롤백된다 → 기록은 커밋한 뒤 블록 밖에서 예외
- Windows는 일부 포트 범위를 예약해 둔다(예: 8765 → `WinError 10013`). 웹은 기본 8000 사용, `netsh interface ipv4 show excludedportrange protocol=tcp`로 확인
- bash에서 `python - <<EOF`로 넘긴 스크립트는 cp949로 읽혀 한글 문자열 비교가 조용히 실패한다 → 한글이 든 수정은 Edit 도구, 아니면 `PYTHONUTF8=1`
- 여러 프로세스(색인·웹·평가)가 같은 데이터 폴더를 연다 → 공유 자원 정리(작업 폴더 등)는 소유 프로세스가 살아 있는지 확인하고 지울 것
- SQLite는 지운 행의 id를 재사용한다 → "바뀌었나" 판단을 id 목록만으로 하지 말고 내용까지 해시
- `.gitignore`의 `index/` 같은 폴더 규칙은 모든 깊이에 걸린다(`src/satsat/index/`까지 무시됨) → 루트 폴더는 `/index/`처럼 앞에 `/`. 커밋 후 `git ls-files`로 확인 
- PRD-8 용어 검사는 공백·기호를 지우고 비교한다 → `OCR_VERSION`·`page_ocr VALUES`가 약어 "CRV"에 걸림. 식별자·SQL을 이을 때 분야 약어가 생기지 않게 (INSERT는 열 이름을 적기)
- 반복 줄 판정 키에서 숫자를 `#`로 바꾸면 숫자뿐인 줄(표의 값 행)이 전부 같은 키가 되어 지워진다 → 글자 없는 줄은 머리말 후보에서 제외, 쪽 번호 판정은 페이지 끝줄에만
- 한국어 용어 사전 매칭은 부분 문자열이라 짧은 표기가 긴 낱말 안에서 잡힌다('메탄올'⊃'메탄', '탄화수소'⊃'수소') → 긴 쪽을 별도 용어로 등록
- 맑은 고딕은 역슬래시(`\`)를 ₩로 그린다 → 화면에 Windows 경로를 보일 때는 Consolas 등 고정폭 글꼴로
- 한글 자동화로 HTML을 열면 `meta charset`을 무시하고 CP949로 읽는다 → UTF-8 HTML은 글자가 전부 깨짐. HTML을 CP949(`errors="xmlcharrefreplace"`)로 저장. 결과는 꼭 쪽 이미지로 눈 확인
- FLUX schnell은 부정 지시('no flags')를 오히려 그린다 → 있는 것만 묘사, 글자 나올 장면(간판·화면 글자) 피하기, 앉은 단체 사진은 몸이 섞임
- `pip install faster-whisper`는 의존성 onnxruntime(CPU판)이 onnxruntime-directml을 덮어써 둘 다 깨진다(서버가 DLL을 잡고 있으면 반쯤 덮임) → `--no-deps`로 설치
- GPU 메모리가 넘쳐도 오류 없이 **느려지기만** 한다(Windows가 일반 메모리로 넘김, 답변 4~5배 느려짐). `ollama ps`는 100% GPU로 보임 → 성능 카운터 `GPU Process Memory(*)\Shared Usage`로 확인. 웹 서버 둘이 모델을 각자 올리는 것 주의
- pypdfium2 `get_text_range`는 일부 PDF에서 낱말 끝에 U+FFFE·U+FFFF를 끼워 넣는다('작성￾') → 추출에서 버림(눈에 안 보여 토큰이 조용히 안 맞음)
- 웹 서버가 임베딩 모델을 CPU에 올려 두면 옵션 없는 색인 임베딩도 그 CPU 모델을 쓴다(수십 배 느림) → 문서 임베딩은 `num_gpu`를 명시
- 실험 스크립트가 작업 폴더(`work/`)에 원본 사본·변환 결과를 남기면 EFS여도 규칙 위반 → 실험 끝나면 정리(`clean`), 출품 전 `cli security-scan`으로 0건 확인
