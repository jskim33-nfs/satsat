<#
.SYNOPSIS
  평가셋 작성용 엑셀 양식 생성 (MS Excel COM).
  결과 파일은 git 제외 경로(domains/<팩>/eval/)에 만든다. 작성 후 eval/import 스크립트로 questions.jsonl 변환.
#>
param(
    [string]$OutPath = (Join-Path $PSScriptRoot "..\domains\fire-investigation\eval\평가셋_작성양식.xlsx")
)
$ErrorActionPreference = "Stop"
$OutPath = [IO.Path]::GetFullPath($OutPath)
if (Test-Path $OutPath) { throw "이미 있음(덮어쓰지 않음): $OutPath" }

$types = @(
    @("exact_term", "정확한 전문용어·약어·장비명으로 묻기", 5, "RVR 부탄캔 상부경판 시험 기준"),
    @("no_term", "용어를 모르는 사람처럼 풀어서 묻기", 7, "부탄캔 윗부분에 파인 홈 모양에 따라 종류가 어떻게 나뉘나"),
    @("visual", "그림·도식·그래프가 답인 질문", 6, "리튬배터리 열폭주 때 나오는 가스를 그래프로 정리한 자료"),
    @("scanned", "스캔(이미지) PDF 속 표·그림이 답", 3, "OO 스캔 보고서의 시험 결과 표"),
    @("image_text_link", "사진과 그 사진을 설명하는 본문을 함께 찾기", 3, "전기적 용융흔 단면을 사진으로 설명한 SOP"),
    @("excel", "엑셀 표 데이터가 답", 2, "제1석유류 저장량이 지정수량 10배 넘는 시설"),
    @("recall", "제품 리콜 정보 연계", 1, "딤채 김치냉장고 화재"),
    @("no_answer", "자료에 없는 질문 (정답 파일 비움)", 3, "자료에 없는 주제의 질문")
)

$xl = New-Object -ComObject Excel.Application
$xl.Visible = $false
$xl.DisplayAlerts = $false
try {
    $wb = $xl.Workbooks.Add()
    while ($wb.Worksheets.Count -gt 1) { $wb.Worksheets.Item($wb.Worksheets.Count).Delete() }

    # ── 시트 1: 질문 ──
    $ws = $wb.Worksheets.Item(1)
    $ws.Name = "질문"
    $hdr = @("id", "질문", "유형", "정답 파일(샘플 폴더 기준 경로)", "정답 페이지", "꼭 나와야 할 단어", "메모")
    for ($j = 0; $j -lt $hdr.Count; $j++) { $ws.Cells.Item(1, $j + 1).Value2 = $hdr[$j] }
    $ws.Range("A1:G1").Font.Bold = $true
    $ws.Range("A1:G1").Interior.Color = 0xE0E0E0
    for ($i = 1; $i -le 50; $i++) { $ws.Cells.Item($i + 1, 1).Value2 = ("q{0:D3}" -f $i) }
    # 예시 1행
    $ws.Cells.Item(2, 2).Value2 = "(예시) 폭발방지장치가 있는 부탄캔의 상부경판 홈 형태별 종류"
    $ws.Cells.Item(2, 3).Value2 = "no_term"
    $ws.Cells.Item(2, 4).Value2 = "참고자료\교육자료\부탄캔_교육.pptx"
    $ws.Cells.Item(2, 5).Value2 = "'12,13"
    $ws.Cells.Item(2, 6).Value2 = "RVR, CRV"
    $ws.Cells.Item(2, 7).Value2 = "예시 행 - 지우고 쓰세요"
    $ws.Range("A2:G2").Font.Italic = $true
    $ws.Range("A2:G2").Font.Color = 0x808080
    $typeList = ($types | ForEach-Object { $_[0] }) -join ","
    $v = $ws.Range("C2:C51").Validation
    $v.Delete()
    [void]$v.Add(3, 1, 1, $typeList)
    $ws.Range("E2:E51").NumberFormat = "@"
    $ws.Columns.Item(1).ColumnWidth = 6
    $ws.Columns.Item(2).ColumnWidth = 60
    $ws.Columns.Item(3).ColumnWidth = 16
    $ws.Columns.Item(4).ColumnWidth = 45
    $ws.Columns.Item(5).ColumnWidth = 12
    $ws.Columns.Item(6).ColumnWidth = 20
    $ws.Columns.Item(7).ColumnWidth = 30
    $ws.Range("B2:B51").WrapText = $true
    [void]$ws.Range("A2").Select()
    $xl.ActiveWindow.FreezePanes = $false

    # ── 시트 2: 작성법 ──
    $g = $wb.Worksheets.Add([Type]::Missing, $ws)
    $g.Name = "작성법"
    $lines = @(
        "평가셋 작성법 (30문항 목표, 많을수록 좋음)",
        "",
        "1. 질문: 실제 동료가 검색창에 칠 법한 문장으로. 파일명·문서 제목을 그대로 베끼지 않는다.",
        "2. 유형: 드롭다운에서 선택. 아래 '유형별 목표 개수' 참고.",
        "3. 정답 파일: E:\satsat-samples 아래 경로. 탐색기 주소창 복사 후 앞부분(E:\satsat-samples\)만 지우면 됨.",
        "   - 답이 되는 파일이 여러 개면 ; 로 구분 (예: 참고자료\a.hwp; 참고자료\b.pdf)",
        "4. 정답 페이지: 답이 있는 쪽 번호 (PPT는 슬라이드 번호, 엑셀은 시트 이름). 여러 쪽이면 쉼표 (12,13).",
        "   - 파일이 여러 개면 페이지도 ; 로 순서 맞춤 (예: 12,13; 4)",
        "   - 쪽 번호는 한글·PowerPoint·PDF 뷰어에 보이는 실제 순번 (인쇄된 쪽번호가 아님)",
        "5. 꼭 나와야 할 단어: 정답 화면/답변에 반드시 있어야 하는 핵심 단어 (선택)",
        "6. no_answer 유형: 샘플 자료에 '없는' 내용을 묻는다. 정답 파일·페이지는 비운다.",
        "   - 비슷한 주제는 있지만 정확한 답은 없는 질문이 가장 좋다 (지어내기 유혹이 큰 질문).",
        "",
        "팁",
        "- 이미 알고 있는 자료를 떠올리고 → 그 자료를 모르는 사람이 어떻게 물을지 상상해서 쓴다.",
        "- 같은 자료로 질문을 여러 개 만들지 말고, 서로 다른 파일·폴더에 고르게 분포시킨다.",
        "- 쉬운 질문만 넣지 말 것. 기존 검색기로 못 찾던 질문이 가장 가치 있다.",
        "- 이 파일은 git에 올라가지 않는다 (자료 내용 포함). 실제 기관 자료의 개인정보는 질문에 쓰지 않는다.",
        "",
        "유형별 목표 개수 (30문항 기준)"
    )
    for ($i = 0; $i -lt $lines.Count; $i++) { $g.Cells.Item($i + 1, 1).Value2 = $lines[$i] }
    $g.Cells.Item(1, 1).Font.Bold = $true
    $g.Cells.Item(1, 1).Font.Size = 14
    $r0 = $lines.Count + 1
    $g.Cells.Item($r0, 1).Value2 = "유형"
    $g.Cells.Item($r0, 2).Value2 = "설명"
    $g.Cells.Item($r0, 3).Value2 = "개수"
    $g.Cells.Item($r0, 4).Value2 = "예시"
    $g.Range($g.Cells.Item($r0, 1), $g.Cells.Item($r0, 4)).Font.Bold = $true
    for ($i = 0; $i -lt $types.Count; $i++) {
        $row = [int]($r0 + 1 + $i)
        for ($j = 0; $j -lt 4; $j++) { $g.Cells.Item($row, [int]($j + 1)).Value2 = [string]$types[$i][$j] }
    }
    $g.Columns.Item(1).ColumnWidth = 18
    $g.Columns.Item(2).ColumnWidth = 40
    $g.Columns.Item(3).ColumnWidth = 6
    $g.Columns.Item(4).ColumnWidth = 60
    $g.Move($ws)  # 작성법을 첫 시트로

    New-Item -ItemType Directory -Force (Split-Path $OutPath) | Out-Null
    $wb.SaveAs($OutPath, 51)
    $wb.Close($false)
    Write-Host "생성: $OutPath"
}
finally {
    $xl.Quit()
    [void][Runtime.InteropServices.Marshal]::ReleaseComObject($xl)
}
