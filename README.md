# AUTOPDF 2.0 — CAD 도면 PDF 변환기 + 하네스 검수

> 2.0 추가 기능: **도면번호별 개별 PDF 저장**, **하네스 검수 탭**. (1.0은 별도 폴더/GitHub `v1.0.0` 태그에 그대로 보관)

AutoCAD 도면(DWG/DXF) 안의 **도면틀마다 PDF 한 페이지**씩 AutoCAD로 PLOT해서 하나의 PDF로 합치는 Windows 앱.
**AutoCAD 또는 AutoCAD LT가 설치된 PC 전용** (DWG TrueView는 PLOT이 막혀 있어 사용 불가).
페이지 순서는 **도면번호 순서**(표제란 DWG NO.: 001-00000-0 → 001-00001-0 → 001-30000-0 …), 번호가 없는 도면은 뒤에 **왼쪽 → 오른쪽, 위 → 아래**.

## 기능 요약

| 기능 | 내용 |
|---|---|
| 도면 선택 | **도면 선택 (DWG)...** 버튼으로 DWG/DXF 파일을 고름 (여러 개 가능) |
| 도면틀 자동 감지 | 모델공간에서 같은 크기로 반복되는 A 규격 비율의 블록/사각형을 도면틀로 인식 |
| 도면틀 지정 | 틀만 그린 DWG/DXF(권장: 블록 이름과 크기로 찾음) 또는 틀 이미지/PDF(비율로 찾음) |
| 도면틀 블록 | "블록 목록 읽기" 후 도면틀 블록을 직접 선택 가능 |
| 출력 | AutoCAD `accoreconsole` + `DWG To PDF.pc3`로 도면틀 창 영역을 PLOT |
| 색상 | 흑백(monochrome.ctb) / 컬러(acad.ctb) |
| 용지 | A4 ~ A1, 또는 도면틀 크기에 맞는 용지 |
| 저장 방식 | 하나의 PDF로 합치기 / 도면번호별 개별 PDF / 둘 다 |
| 저장 위치 | 원본과 같은 폴더(또는 지정 폴더)에 `원본이름.pdf`, 개별 PDF는 `원본이름\GTIP001-61204-0.pdf` (표제란 Code / DWG NO. 이름) |
| 완료 후 | 만든 PDF(개별 저장은 폴더)를 자동으로 열기 (끌 수 있음) |

## 하네스 검수 탭

도면번호(도면틀)마다 오른쪽 아래 **부품 LIST**와 도면 본문을 비교한다. **CABLE은 제외.**

| 품명 | 비교 방법 |
|---|---|
| CONNECTOR | 사양이 도면 본문에 **수량만큼** 적혀 있어야 통과 (예: SMP-03V-NC 5개 → 결선표 5개). CABLE LIST에 케이블이 여러 개면 `도면 개수 × 케이블 수`도 통과 |
| TERMINAL 등 | **사양만** 비교 (도면 본문에 있으면 통과. PENHOLE ↔ PENHOLE (CE005010) 일치) |
| 도면 결선표 머리칸 | ("탈피길이" 왼쪽 칸) 부품 LIST에 없는 부품이면 표시 |

결과는 통과 / 불합격 / 부품 LIST 없음으로 나눠 보고, 행을 누르면 세부 내용(확인 필요 · 일치 · 부품 LIST · 결선표 머리칸)이 나온다. CSV(Excel)로 저장 가능.
글자는 DWG에서 읽는다 (이 도면들의 PDF는 기울임 글꼴 때문에 PDF 글자 정보가 깨져 있어 비교에 쓸 수 없음).

## 동작 방식

```
DWG → AutoCAD(DXFOUT) → 도면틀·도면번호 찾기 → AutoCAD(-PLOT 창 영역, 1장씩) → PDF 병합 → PDF 열기
```

실측 (AutoCAD LT 2025): 119장 약 2분 30초.

## 파일 구성

| 파일 | 역할 |
|---|---|
| `app.py` | tkinter GUI (+ `--convert` 명령줄 모드) |
| `assets/` | 앱 아이콘(`autopdf.ico`)과 창 상단 로고(`logo.png`) |
| `converter.py` | 변환 (AutoCAD 실행, 도면틀 감지, 도면번호 순서, PDF 병합) |
| `build.ps1` | PyInstaller로 EXE 빌드 → Inno Setup으로 설치파일 생성 (`output/`) |
| `installer.iss` | Inno Setup 스크립트 (버전: `MyAppVersion`, `app.py`의 `APP_VERSION`과 함께 올림) |
| `setup_dev.ps1` | 새 PC 개발환경 준비 (Python, Inno Setup, 패키지) |
| `requirements.txt` | Python 패키지 (버전 고정) |
| `CLAUDE.md` | 수정 작업용 기술 메모 |

## 새 PC에서 수정/빌드하기

```powershell
git clone https://github.com/upup749-debug/TEST1.git
cd TEST1
powershell -ExecutionPolicy Bypass -File .\setup_dev.ps1   # 최초 1회
powershell -ExecutionPolicy Bypass -File .\build.ps1       # 설치파일: output\AUTOPDF_Setup_<버전>.exe
```

개발 중 바로 실행: `python app.py`
명령줄 테스트: `python app.py --convert <도면.dwg> [출력.pdf] [--log 기록.txt]`

## 참고

- 흰색 글자, PC에 없는 SHX 글꼴(예: `kordansun.shx`)을 쓴 글자는 AutoCAD가 출력하지 않는다. 글꼴은 AutoCAD의 `Fonts` 폴더에 넣으면 출력된다.

## 사용한 오픈소스

- [ezdxf](https://github.com/mozman/ezdxf) 1.4.5 (MIT) — DXF 읽기 (도면틀·도면번호)
- [PyMuPDF](https://github.com/pymupdf/PyMuPDF) (AGPL-3.0) — PDF 병합
- PyInstaller, Inno Setup — 패키징
