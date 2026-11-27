# 합성 사진 생성 도구 (FLUX.1-schnell, D-30)

행정(재난 업무) 합성 자료의 행사·현장 사진을 이 PC에서 만든다. 샅샅 본체와 **분리된 가상환경**을 쓴다.

```powershell
# 설치 (한 번)
py -3.11 -m venv tools\imagegen\.venv
tools\imagegen\.venv\Scripts\python -m pip install torch --index-url https://download.pytorch.org/whl/cu128
tools\imagegen\.venv\Scripts\python -m pip install -r tools\imagegen\requirements.txt

# 생성: 장면 목록(JSON) → PNG
$env:HF_HOME = "E:\models\huggingface"
tools\imagegen\.venv\Scripts\python tools\imagegen\gen.py --scenes 장면.json --out <저장 폴더>
```

- 모델: black-forest-labs/FLUX.1-schnell (Apache-2.0), 4단계 추론. 모델 파일은 `E:\models\huggingface`.
- 실존 인물 없음. 결과 사진은 저장소 밖(합성 자료 폴더)에만 둔다.
