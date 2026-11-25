# eval

엔진 공통 평가 스크립트. 평가 로직은 `src/satsat/evaluation/`, 이 폴더는 실행 스크립트만.

1. 작성 양식 → 평가셋: `.venv\Scripts\python eval/import_questions.py`
   - 입력: `domains/<팩>/eval/평가셋_작성양식.xlsx` ('질문' 시트), 출력: 팩의 `eval/questions.jsonl` (둘 다 git 제외)
   - 정답 파일은 원본 폴더 기준 경로. 여러 개면 줄바꿈·`;`, 페이지도 같은 순서로 `;`. 페이지 `12,13`·`12-14`
2. 평가: `.venv\Scripts\python eval/run_eval.py --config all --data-dir E:\satsat-data --embedder bge-m3`
   - 구성: `bm25` · `bm25+dict`(용어 사전 확장) · `vector` · `default`(키워드+사전+벡터 RRF) — `satsat.evaluation.runner.CONFIGS`
   - 벡터 구성은 `--embedder <키>` 필요(먼저 `python -m satsat.cli embed --model <키>`)
   - 지표: 문서 R@5, 쪽 R@5(정답 쪽이 있는 문항), MRR@10 — 전체·유형별
   - `no_answer`·`recall` 문항은 검색 채점에서 제외(답변·리콜 평가에서)

결과(`eval/results/<날짜>_<구성>.json`)에는 문항 id와 숫자만 담고 git에 올리지 않는다. 요약은 `docs/EVALUATION.md` 실험표에 기록한다.
