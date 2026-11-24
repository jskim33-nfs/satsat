<#
.SYNOPSIS
  합성(가상) 엑셀 샘플 생성기. MS Excel COM 자동화를 사용한다.

.DESCRIPTION
  재난관리·위험물·화재조사 주제의 가상 엑셀 파일(.xlsx 8개, .xls 4개)을 만든다.
  모든 기관명·인물·주소·제품명·연락처는 가상이며, 물성값은 교육용 근사치다.
  추출 기능 시험을 위해 다음 경우를 일부러 포함한다:
  여러 시트, 2단 병합 헤더, 한 시트 내 복수 표 영역, 수식, 차트, 숨김 시트, 가짜 PII 패턴.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\make_synthetic_excel.ps1 -OutDir E:\satsat-samples\합성_엑셀
#>
param(
    [string]$OutDir = "E:\satsat-samples\합성_엑셀"
)

$ErrorActionPreference = "Stop"

# 저장소 안에는 만들지 않는다 (자료는 저장소 밖에 둔다)
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path.TrimEnd('\') + '\'
$outFull = [IO.Path]::GetFullPath($OutDir)
if (($outFull.TrimEnd('\') + '\').StartsWith($repoRoot, [StringComparison]::OrdinalIgnoreCase)) {
    throw "출력 폴더는 저장소 밖이어야 합니다: $outFull"
}
New-Item -ItemType Directory -Force $outFull | Out-Null

$rand = [System.Random]::new(20261124)
function Pick($arr) { $arr[$rand.Next($arr.Count)] }
function Rnd([double]$lo, [double]$hi, [int]$digits = 1) { [math]::Round($lo + $rand.NextDouble() * ($hi - $lo), $digits) }
function RDate([int]$year) { ([datetime]"$year-01-01").AddDays($rand.Next(0, 365)).ToString("yyyy-MM-dd") }
function NewRows { , ([System.Collections.Generic.List[object]]::new()) }

$xl = New-Object -ComObject Excel.Application
$xl.Visible = $false
$xl.DisplayAlerts = $false

function New-Book([string]$firstSheet) {
    $wb = $xl.Workbooks.Add()
    while ($wb.Worksheets.Count -gt 1) { $wb.Worksheets.Item($wb.Worksheets.Count).Delete() }
    $wb.Worksheets.Item(1).Name = $firstSheet
    return $wb
}

function Add-Sheet($wb, [string]$name) {
    $ws = $wb.Worksheets.Add([Type]::Missing, $wb.Worksheets.Item($wb.Worksheets.Count))
    $ws.Name = $name
    return $ws
}

# 2차원 표를 (row, col)부터 쓴다. 첫 행은 헤더(굵게). 다음 빈 행 번호를 돌려준다.
function Write-Table($ws, [int]$row, [int]$col, $rows, [switch]$NoHeader) {
    $r = $rows.Count
    $c = 0
    foreach ($x in $rows) { if ($x.Count -gt $c) { $c = $x.Count } }
    $arr = New-Object 'object[,]' $r, $c
    for ($i = 0; $i -lt $r; $i++) {
        for ($j = 0; $j -lt $rows[$i].Count; $j++) { $arr[$i, $j] = $rows[$i][$j] }
    }
    $rng = $ws.Range($ws.Cells.Item($row, $col), $ws.Cells.Item($row + $r - 1, $col + $c - 1))
    $rng.Value2 = $arr
    $rng.Borders.LineStyle = 1
    if (-not $NoHeader) {
        $hdr = $ws.Range($ws.Cells.Item($row, $col), $ws.Cells.Item($row, $col + $c - 1))
        $hdr.Font.Bold = $true
        $hdr.Interior.Color = 0xEFEFEF
    }
    return $row + $r
}

function Save-Book($wb, [string]$name, [int]$format) {
    foreach ($ws in $wb.Worksheets) { [void]$ws.UsedRange.Columns.AutoFit() }
    $wb.Worksheets.Item(1).Activate()
    $path = Join-Path $outFull $name
    if (Test-Path $path) { Remove-Item $path }
    $wb.SaveAs($path, $format)
    $wb.Close($false)
    Write-Host "생성: $name"
}

$XLSX = 51
$XLS = 56

try {
    # ── 1. 위험물 저장·취급 현황 (수식: 지정수량 배수, 판정) ──
    $wb = New-Book "저장소별 현황"
    $ws = $wb.Worksheets.Item(1)
    $kinds = @(
        @("제4류", "특수인화물", 50, "디에틸에테르"),
        @("제4류", "제1석유류(비수용성)", 200, "휘발유"),
        @("제4류", "제1석유류(비수용성)", 200, "톨루엔"),
        @("제4류", "제1석유류(수용성)", 400, "아세톤"),
        @("제4류", "알코올류", 400, "메탄올"),
        @("제4류", "알코올류", 400, "에탄올"),
        @("제4류", "제2석유류(비수용성)", 1000, "등유"),
        @("제4류", "제2석유류(비수용성)", 1000, "경유"),
        @("제4류", "제3석유류(비수용성)", 2000, "중유"),
        @("제4류", "제4석유류", 6000, "기어유"),
        @("제4류", "동식물유류", 10000, "아마인유")
    )
    $sites = @("가상산업(주) 제1공장", "가상화학(주) 울산가상공장", "가상물류센터", "가상도장(주)")
    $stores = @("옥외탱크저장소 1호", "옥외탱크저장소 2호", "옥내저장소 A동", "지하탱크저장소", "일반취급소(도장)", "옥외저장소 B")
    $rows = NewRows
    $rows.Add(@("시설ID", "사업장", "저장소", "유별", "품명", "물질", "지정수량(L)", "최대저장량(L)", "지정수량 배수", "판정"))
    for ($i = 1; $i -le 30; $i++) {
        $k = Pick $kinds
        $r = $i + 1
        $amount = [math]::Round($k[2] * (Rnd 0.2 15 2) / 10) * 10
        $rows.Add(@(("HZ-{0:D3}" -f $i), (Pick $sites), (Pick $stores), $k[0], $k[1], $k[3], $k[2], $amount,
                "=ROUND(H$r/G$r,2)", "=IF(I$r>=1,""허가대상"",""소량위험물"")"))
    }
    [void](Write-Table $ws 1 1 $rows)
    $ws2 = Add-Sheet $wb "품명 기준"
    $rows = NewRows
    $rows.Add(@("유별", "품명", "지정수량(L)", "대표 물질"))
    foreach ($k in ($kinds | Sort-Object { $_[2] } -Unique)) { $rows.Add(@($k[0], $k[1], $k[2], $k[3])) }
    [void](Write-Table $ws2 1 1 $rows)
    Save-Book $wb "위험물_저장취급_현황.xlsx" $XLSX

    # ── 2. 화학물질 물성 요약 ──
    $wb = New-Book "물성표"
    $ws = $wb.Worksheets.Item(1)
    $rows = NewRows
    $rows.Add(@("물질명", "영문명", "CAS 번호", "인화점(℃)", "폭발하한(vol%)", "폭발상한(vol%)", "발화점(℃)", "증기비중(공기=1)", "권장 소화방법"))
    $rows.Add(@("아세톤", "Acetone", "67-64-1", -20, 2.5, 12.8, 465, 2.0, "알코올형 포, 이산화탄소, 분말"))
    $rows.Add(@("톨루엔", "Toluene", "108-88-3", 4, 1.1, 7.1, 480, 3.1, "포, 이산화탄소, 분말"))
    $rows.Add(@("메탄올", "Methanol", "67-56-1", 11, 6.0, 36, 464, 1.1, "알코올형 포, 분무주수"))
    $rows.Add(@("에탄올", "Ethanol", "64-17-5", 13, 3.3, 19, 363, 1.6, "알코올형 포, 분무주수"))
    $rows.Add(@("휘발유", "Gasoline", "86290-81-5", -43, 1.4, 7.6, 280, 3.5, "포, 분말 (봉상주수 금지)"))
    $rows.Add(@("경유", "Diesel fuel", "68334-30-5", 55, 0.6, 7.5, 210, 4.0, "포, 분말"))
    $rows.Add(@("수소", "Hydrogen", "1333-74-0", "해당없음", 4.0, 75, 500, 0.07, "가스 차단 후 냉각주수"))
    $rows.Add(@("프로판", "Propane", "74-98-6", -104, 2.1, 9.5, 450, 1.5, "가스 차단 후 냉각주수"))
    $rows.Add(@("부탄", "n-Butane", "106-97-8", -60, 1.8, 8.4, 365, 2.0, "가스 차단 후 냉각주수"))
    $rows.Add(@("암모니아", "Ammonia", "7664-41-7", "해당없음", 15, 28, 651, 0.6, "누출 차단, 분무주수로 흡수"))
    $rows.Add(@("메탄", "Methane", "74-82-8", -188, 5.0, 15, 537, 0.55, "가스 차단 후 냉각주수"))
    $rows.Add(@("아세틸렌", "Acetylene", "74-86-2", -18, 2.5, 100, 305, 0.9, "가스 차단, 용기 냉각"))
    $last = Write-Table $ws 1 1 $rows
    $ws.Cells.Item($last + 1, 1).Value2 = "※ 합성 시험용 자료. 값은 교육용 근사치이며 실제 업무에는 해당 물질의 SDS를 확인할 것."
    Save-Book $wb "화학물질_물성_요약.xlsx" $XLSX

    # ── 3. 화재사고 월별 통계 (연도별 시트, 합계 수식) ──
    $causes = @("전기적 요인", "부주의", "기계적 요인", "화학적 요인", "가스누출", "교통사고", "방화(의심)", "미상")
    $wb = New-Book "2024"
    foreach ($year in 2024, 2025, 2026) {
        if ($year -eq 2024) { $ws = $wb.Worksheets.Item(1) } else { $ws = Add-Sheet $wb "$year" }
        $rows = NewRows
        $rows.Add(@("월") + $causes + @("합계"))
        for ($m = 1; $m -le 12; $m++) {
            $r = $m + 1
            $vals = foreach ($c in $causes) { $rand.Next(2, 40) }
            $rows.Add(@("$m월") + $vals + @("=SUM(B${r}:I${r})"))
        }
        $sumRow = @("합계")
        foreach ($colL in "B", "C", "D", "E", "F", "G", "H", "I", "J") { $sumRow += "=SUM(${colL}2:${colL}13)" }
        $rows.Add($sumRow)
        [void](Write-Table $ws 1 1 $rows)
        $ws.Range("A14:J14").Font.Bold = $true
    }
    Save-Book $wb "화재사고_월별통계_가상시.xlsx" $XLSX

    # ── 4. 리튬이온배터리 열폭주 시험 (한 시트 복수 표, 차트) ──
    $wb = New-Book "시험조건"
    $ws = $wb.Worksheets.Item(1)
    $ws.Cells.Item(1, 1).Value2 = "[표 1] 시험 셀 사양"
    $ws.Cells.Item(1, 1).Font.Bold = $true
    $rows = NewRows
    $rows.Add(@("항목", "NCM-가상A", "LFP-가상B"))
    $rows.Add(@("형태", "파우치형", "각형"))
    $rows.Add(@("공칭용량(Ah)", 60, 50))
    $rows.Add(@("공칭전압(V)", 3.65, 3.2))
    $rows.Add(@("중량(g)", 860, 1020))
    $next = Write-Table $ws 2 1 $rows
    $ws.Cells.Item($next + 2, 1).Value2 = "[표 2] 시험 환경"
    $ws.Cells.Item($next + 2, 1).Font.Bold = $true
    $rows = NewRows
    $rows.Add(@("항목", "값"))
    $rows.Add(@("챔버 체적(L)", 200))
    $rows.Add(@("가열 방식", "측면 히터 가열 (5℃/min)"))
    $rows.Add(@("챔버 분위기", "질소 치환"))
    $rows.Add(@("가스 분석", "FTIR + GC-TCD"))
    [void](Write-Table $ws ($next + 3) 1 $rows)

    $ws = Add-Sheet $wb "가스분석"
    $rows = NewRows
    $rows.Add(@("시험번호", "셀", "SOC(%)", "열폭주 발생", "최고온도(℃)", "H2(ppm)", "CO(ppm)", "CO2(ppm)", "CH4(ppm)", "C2H4(ppm)"))
    $summary = @{}
    $n = 0
    foreach ($cell in "NCM-가상A", "LFP-가상B") {
        foreach ($soc in 25, 50, 75, 100) {
            foreach ($rep in 1, 2) {
                $n++
                $isNcm = $cell.StartsWith("NCM")
                $f = $soc / 100.0
                if ($isNcm) { $scale = 1.0 } else { $scale = 0.45 }
                $runaway = if ((-not $isNcm) -and $soc -le 25) { "X" } else { "O" }
                if ($isNcm) { $tmax = [int](420 + 380 * $f + $rand.Next(-30, 30)) } else { $tmax = [int](180 + 220 * $f + $rand.Next(-20, 20)) }
                $h2 = [int](9000 * $f * $scale * (Rnd 0.85 1.15 2))
                $co = [int](12000 * $f * $scale * (Rnd 0.85 1.15 2))
                $co2 = [int](20000 * (0.6 + $f) * $scale * (Rnd 0.85 1.15 2))
                $ch4 = [int](1500 * $f * $scale * (Rnd 0.8 1.2 2))
                $c2h4 = [int](1100 * $f * $scale * (Rnd 0.8 1.2 2))
                $rows.Add(@(("T-{0:D2}" -f $n), $cell, $soc, $runaway, $tmax, $h2, $co, $co2, $ch4, $c2h4))
                $key = "$cell|$soc"
                if (-not $summary.ContainsKey($key)) { $summary[$key] = @(0, 0) }
                $summary[$key] = @(($summary[$key][0] + $h2 / 2), ($summary[$key][1] + $co / 2))
            }
        }
    }
    [void](Write-Table $ws 1 1 $rows)

    $ws = Add-Sheet $wb "그래프"
    $rows = NewRows
    $rows.Add(@("SOC(%)", "NCM H2", "NCM CO", "LFP H2", "LFP CO"))
    foreach ($soc in 25, 50, 75, 100) {
        $a = $summary["NCM-가상A|$soc"]; $b = $summary["LFP-가상B|$soc"]
        $rows.Add(@("SOC $soc%", [int]$a[0], [int]$a[1], [int]$b[0], [int]$b[1]))
    }
    [void](Write-Table $ws 1 1 $rows)
    $co = $ws.ChartObjects().Add(320, 10, 480, 300)
    $co.Chart.ChartType = 51
    $co.Chart.SetSourceData($ws.Range("A1:E5"))
    $co.Chart.HasTitle = $true
    $co.Chart.ChartTitle.Text = "열폭주 시 SOC별 발생 가스 농도 (평균, ppm)"
    Save-Book $wb "리튬이온배터리_열폭주_가스시험.xlsx" $XLSX

    # ── 5. 소방시설 자체점검표 (2단 병합 헤더) ──
    $wb = New-Book "점검표"
    $ws = $wb.Worksheets.Item(1)
    $items = @(
        @("소화기", "압력게이지 정상 범위"), @("소화기", "설치 위치 표지"),
        @("옥내소화전", "방수압력 0.17MPa 이상"), @("옥내소화전", "호스 결합 상태"),
        @("자동화재탐지설비", "감지기 작동시험"), @("자동화재탐지설비", "수신기 예비전원"),
        @("스프링클러", "헤드 변형·도장 여부"), @("스프링클러", "유수검지장치 작동"),
        @("유도등", "상시 점등 상태"), @("유도등", "비상전원 20분 이상"),
        @("피난기구", "완강기 고정 상태"), @("가스누설경보기", "작동 시험")
    )
    $hdr1 = @("구분", "점검항목", "1분기", "", "2분기", "", "3분기", "", "4분기", "")
    $hdr2 = @("", "", "결과", "비고", "결과", "비고", "결과", "비고", "결과", "비고")
    $rows = NewRows
    $rows.Add($hdr1); $rows.Add($hdr2)
    foreach ($it in $items) {
        $line = @($it[0], $it[1])
        foreach ($q in 1..4) {
            if ($rand.NextDouble() -lt 0.85) { $line += "양호"; $line += "" } else { $line += "불량"; $line += (Pick @("교체 요청", "재점검 예정", "업체 수리 완료")) }
        }
        $rows.Add($line)
    }
    [void](Write-Table $ws 1 1 $rows)
    $ws.Range("A2:J2").Font.Bold = $true
    $ws.Range("A2:J2").Interior.Color = 0xEFEFEF
    foreach ($addr in "A1:A2", "B1:B2", "C1:D1", "E1:F1", "G1:H1", "I1:J1") {
        $ws.Range($addr).Merge()
        $ws.Range($addr).HorizontalAlignment = -4108
    }
    Save-Book $wb "소방시설_자체점검표_가상빌딩.xlsx" $XLSX

    # ── 6. 재난대응 비상연락망 (가짜 PII 패턴) ──
    $wb = New-Book "연락망"
    $ws = $wb.Worksheets.Item(1)
    $orgs = @("가상시 재난안전과", "가상소방서 현장대응단", "가상구청 안전총괄과", "가상가스(주) 안전팀", "가상전력 가상지사", "가상경찰서 상황실")
    $roles = @("상황총괄", "현장지휘", "대피지원", "유관기관 연락", "언론대응", "물자지원")
    $rows = NewRows
    $rows.Add(@("번호", "소속", "직위", "성명", "담당 업무", "사무실", "휴대전화", "이메일"))
    for ($i = 1; $i -le 18; $i++) {
        $rows.Add(@($i, (Pick $orgs), (Pick @("과장", "팀장", "주무관", "대리", "소방위", "소방장")), ("가상인물{0:D2}" -f $i),
                (Pick $roles), ("02-000-{0:D4}" -f (1000 + $i)), ("010-0000-{0:D4}" -f $i), ("user{0:D2}@example.com" -f $i)))
    }
    [void](Write-Table $ws 1 1 $rows)
    $ws2 = Add-Sheet $wb "비상소집 단계"
    $rows = NewRows
    $rows.Add(@("단계", "발령 기준(예시)", "소집 범위", "소집 시한"))
    $rows.Add(@("관심", "기상특보 예비 발표", "상황 담당자", "-"))
    $rows.Add(@("주의", "기상특보 발표, 소규모 피해 발생", "상황총괄·현장지휘", "1시간 이내"))
    $rows.Add(@("경계", "피해 확산 우려", "전 담당자의 1/2", "1시간 이내"))
    $rows.Add(@("심각", "대규모 피해 발생", "전원", "30분 이내"))
    [void](Write-Table $ws2 1 1 $rows)
    Save-Book $wb "재난대응_비상연락망_가상시.xlsx" $XLSX

    # ── 7. 사고조사 접수대장 (숨김 시트, 가짜 차량번호) ──
    $wb = New-Book "접수대장"
    $ws = $wb.Worksheets.Item(1)
    $targets = @("단독주택", "공동주택", "공장", "창고", "음식점", "차량", "전기차 충전소", "주차장")
    $types = @("화재", "화재", "화재", "폭발", "가스누출")
    $sources = @("전기 단락(추정)", "배터리 열폭주(추정)", "담뱃불", "가스 누설 후 착화", "용접 불티", "주방 조리기구 과열", "원인 미상")
    $rows = NewRows
    $rows.Add(@("접수번호", "접수일", "발생일", "발생장소", "대상물", "사고유형", "추정 발화원", "관련 차량번호", "담당", "처리상태"))
    for ($i = 1; $i -le 30; $i++) {
        $t = Pick $targets
        $car = if ($t -in @("차량", "전기차 충전소", "주차장")) { "{0:D2}가 {1:D4}" -f 0, $rand.Next(0, 9999) } else { "" }
        $d = RDate 2026
        $rows.Add(@(("가상-2026-{0:D4}" -f $i), $d, $d, ("가상시 가상구 가상로 {0}" -f $rand.Next(1, 300)), $t,
                (Pick $types), (Pick $sources), $car, ("조사관{0}" -f [char](65 + $rand.Next(0, 4))),
                (Pick @("접수", "조사중", "감정의뢰", "종결"))))
    }
    [void](Write-Table $ws 1 1 $rows)
    $ws2 = Add-Sheet $wb "내부메모"
    $ws2.Cells.Item(1, 1).Value2 = "숨김 시트 시험용 메모: 감정의뢰 건은 회신 후 상태 갱신"
    $ws2.Visible = 0
    Save-Book $wb "사고조사_접수대장_가상.xlsx" $XLSX

    # ── 8. 위험성평가 (수식 등급, 매트릭스) ──
    $wb = New-Book "위험성평가"
    $ws = $wb.Worksheets.Item(1)
    $hz = @(
        @("도장 공정", "유기용제 증기 체류에 의한 화재", "국소배기 설치, 방폭형 전기설비 사용"),
        @("배터리 충전", "리튬이온배터리 과충전에 의한 열폭주", "BMS 과충전 차단, 충전구역 격리"),
        @("용접 작업", "불티 비산에 의한 가연물 착화", "불티비산방지포, 화기감시자 배치"),
        @("보일러실", "LPG 누설 후 착화 폭발", "가스누설경보기, 자동차단밸브"),
        @("분진 취급", "알루미늄 분진 폭발", "집진설비 접지, 분진 청소주기 단축"),
        @("전기실", "배선 노후로 인한 아크 발생", "열화상 점검, 노후 차단기 교체"),
        @("창고", "고적재 가연물의 연소 확대", "적재높이 제한, 스프링클러 살수 장애 제거"),
        @("주방", "식용유 과열 발화", "K급 소화기 비치, 자동소화장치 설치"),
        @("위험물 저장소", "정전기에 의한 인화성 증기 착화", "접지·본딩, 제전복 착용"),
        @("수소 취급", "배관 누설 수소의 상부 축적", "수소감지기, 상부 환기구 설치")
    )
    $rows = NewRows
    $rows.Add(@("No", "공정", "위험요인", "빈도(1~5)", "강도(1~5)", "위험도", "등급", "개선대책"))
    $i = 0
    foreach ($h in $hz) {
        $i++; $r = $i + 1
        $rows.Add(@($i, $h[0], $h[1], $rand.Next(1, 6), $rand.Next(2, 6), "=D$r*E$r",
                "=IF(F$r>=15,""상"",IF(F$r>=8,""중"",""하""))", $h[2]))
    }
    [void](Write-Table $ws 1 1 $rows)
    $ws2 = Add-Sheet $wb "위험도 매트릭스"
    $rows = NewRows
    $rows.Add(@("빈도＼강도", 1, 2, 3, 4, 5))
    foreach ($f in 5, 4, 3, 2, 1) {
        $line = @($f)
        foreach ($s in 1..5) { $line += ($f * $s) }
        $rows.Add($line)
    }
    [void](Write-Table $ws2 1 1 $rows)
    Save-Book $wb "위험성평가표_가상공장.xlsx" $XLSX

    # ── 9. 재난물자 비축현황 (.xls) ──
    $wb = New-Book "비축현황"
    $ws = $wb.Worksheets.Item(1)
    $goods = @(@("모래주머니", "개"), @("양수기", "대"), @("방진마스크", "개"), @("구호텐트", "동"), @("담요", "장"),
        @("생수(2L)", "병"), @("비상식량", "식"), @("응급구급함", "세트"), @("이동식 발전기", "대"), @("휴대용 조명", "개"))
    $rows = NewRows
    $rows.Add(@("비축창고", "품목", "단위", "수량", "유효기한", "최종점검일"))
    foreach ($wh in "가상시 제1비축창고", "가상시 제2비축창고", "가상구 방재창고") {
        foreach ($g in $goods) {
            $exp = if ($g[0] -in @("생수(2L)", "비상식량", "응급구급함")) { RDate 2027 } else { "-" }
            $rows.Add(@($wh, $g[0], $g[1], $rand.Next(5, 2000), $exp, (RDate 2026)))
        }
    }
    [void](Write-Table $ws 1 1 $rows)
    Save-Book $wb "재난물자_비축현황_가상시.xls" $XLS

    # ── 10. 가스시설 안전점검 이력 (.xls) ──
    $wb = New-Book "점검이력"
    $ws = $wb.Worksheets.Item(1)
    $fac = @("가상가스 충전소 A", "가상아파트 LPG 저장소", "가상식당 도시가스 배관", "가상공장 산소 저장탱크", "가상병원 의료가스 배관")
    $chk = @("누설검사", "압력조정기", "가스누설경보기", "배관 부식", "안전밸브", "긴급차단장치")
    $rows = NewRows
    $rows.Add(@("시설", "점검일", "점검항목", "결과", "조치내용"))
    for ($i = 1; $i -le 40; $i++) {
        $ok = $rand.NextDouble() -lt 0.8
        $res = if ($ok) { "적합" } else { "부적합" }
        $act = if ($ok) { "-" } else { Pick @("부품 교체", "재검사 예정", "사용 중지 명령", "보수 완료") }
        $rows.Add(@((Pick $fac), (RDate (Pick @(2025, 2026))), (Pick $chk), $res, $act))
    }
    [void](Write-Table $ws 1 1 $rows)
    Save-Book $wb "가스시설_안전점검이력_가상.xls" $XLS

    # ── 11. 대피소 수용현황 (.xls, 수식) ──
    $wb = New-Book "대피소"
    $ws = $wb.Worksheets.Item(1)
    $places = @("가상초등학교 체육관", "가상중학교 강당", "가상시민회관", "가상주민센터", "가상체육공원", "가상교회 교육관",
        "가상고등학교 체육관", "가상문화센터", "가상복지관", "가상공원 광장")
    $rows = NewRows
    $rows.Add(@("대피소명", "주소", "유형", "수용인원", "현재인원", "수용률", "운영상태"))
    $i = 0
    foreach ($p in $places) {
        $i++; $r = $i + 1
        $cap = $rand.Next(100, 1200)
        $type = if ($p -match "공원|광장") { "실외" } else { "실내" }
        $rows.Add(@($p, ("가상시 가상구 가상로 {0}" -f $rand.Next(1, 300)), $type, $cap, $rand.Next(0, $cap),
                "=ROUND(E$r/D$r*100,1)&""%""", (Pick @("운영중", "운영중", "대기", "폐쇄(점검)"))))
    }
    [void](Write-Table $ws 1 1 $rows)
    Save-Book $wb "대피소_수용현황_가상시.xls" $XLS

    # ── 12. 부탄캔 안전성 시험 (.xls) ──
    $wb = New-Book "시험결과"
    $ws = $wb.Worksheets.Item(1)
    $rows = NewRows
    $rows.Add(@("제품", "내용량(g)", "폭발방지장치", "상부경판 홈 형태", "변형압력(MPa)", "파열압력(MPa)", "가스 방출", "판정"))
    foreach ($c in 65..76) {
        $dev = $rand.NextDouble() -lt 0.7
        $groove = if ($dev) { Pick @("RVR형", "CRV형") } else { "홈 없음" }
        $deform = Rnd 1.3 1.6 2
        if ($dev) { $burst = "파열 없음"; $vent = "O"; $judge = "적합" }
        else { $burst = Rnd 1.6 2.2 2; $vent = "X"; $judge = if ($burst -ge 1.8) { "적합" } else { "부적합" } }
        $rows.Add(@(("가상제품-{0}" -f [char]$c), (Pick @(220, 250)), $(if ($dev) { "있음" } else { "없음" }), $groove, $deform, $burst, $vent, $judge))
    }
    $last = Write-Table $ws 1 1 $rows
    $ws.Cells.Item($last + 1, 1).Value2 = "※ 합성 시험용 자료. 제품명·수치는 가상이다."
    Save-Book $wb "부탄캔_안전성시험_가상제품.xls" $XLS
}
finally {
    $xl.Quit()
    [void][Runtime.InteropServices.Marshal]::ReleaseComObject($xl)
    [GC]::Collect()
}

$readme = @"
합성(가상) 엑셀 샘플 - satsat 시험용
생성: scripts/make_synthetic_excel.ps1 (seed 20261124)
모든 기관명·인물·주소·제품명·연락처는 가상이며 실제와 무관하다.
물성값은 교육용 근사치로, 실제 업무에는 해당 물질의 SDS를 확인할 것.
"@
[IO.File]::WriteAllText((Join-Path $outFull "_README.txt"), $readme, [Text.UTF8Encoding]::new($true))
Write-Host "완료: $outFull"
