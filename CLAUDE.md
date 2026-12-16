# CLAUDE.md — AUTOPDF (formerly MEGAPDF, CadPdfConverter)

Windows desktop app for PCs with **AutoCAD / AutoCAD LT**: DWG/DXF → one PDF page per drawing frame (도면틀), plotted by AutoCAD itself.
Page order: drawing number from the title block, then left→right, top→bottom. When done, the finished PDFs open in the default viewer (option).
User-facing overview: README.md. The user communicates in Korean; UI strings are Korean.

App/exe/installer name: AUTOPDF. **This folder is version 2.0.0** (adds per-drawing PDF save + 하네스 검수 tab); 1.0.0 stays untouched in the TEST1 repo (tag `v1.0.0`). Version lives in two places: `MyAppVersion` in `installer.iss` and `APP_VERSION` in `app.py` — bump both. Same AppId as 1.0 → 2.0 installs over it.

## 2.0 additions
- `Options.save_mode`: `merged` | `split` | `both`. Split = the per-frame PLOT PDFs copied to `<out dir>/<drawing stem>/<DWG NO>.pdf` (`split_names()`: invalid chars → `_`, no number → `<stem>_<nnn>`, repeats → `_2`).
- `harness.py`: per frame, texts (TEXT/MTEXT, frame-relative) → 부품 LIST rows (right half, lower 45 %, anchored on the 품명 column found via CONNECTOR/TERMINAL/CABLE) → checks. CONNECTOR: exact-spec count in the body == 수량, or count × CABLE LIST 수량 sum (one drawing for several cables). Same spec on several 부품 LIST rows is added up. TERMINAL/other: spec contained in any body text. Body headers (text left of "탈피길이") not explained by any 부품 LIST spec are reported. CABLE skipped. Texts come from the DWG, not the PDF (italic fonts make the PDF text layer garbled).
- GUI: `ttk.Notebook` with "PDF 변환" and "하네스 검수" tabs, shared progress/cancel/log. CLI: `--convert ... [--split|--both]`, `--check <dwg>`.
Icon + header logo in `assets/` (made from the MEGASEN logo). Same Inno AppId as the test builds → upgrades them; `UsePreviousAppDir=no`, `UsePreviousGroup=no` + `[InstallDelete]` move them into `{autopf}\AUTOPDF` and remove old folders/shortcuts. Settings: `%APPDATA%\AUTOPDF\settings.json` (read from the old `%APPDATA%\CadPdfConverter` once if the new one does not exist).

## Dev environment
- Python 3.12 at `%LOCALAPPDATA%\Programs\Python\Python312\python.exe` (not on PATH; `python` may be the Store stub).
- Inno Setup 6 at `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe`. `setup_dev.ps1` installs both + packages.
- `build.ps1` builds into `%TEMP%\autopdf_build` (keeps build out of OneDrive) and writes the installer to `output/`.
  Keep `installer.iss` UTF-8 **with BOM** (Korean text; ISCC needs it).
- Size: PIL is excluded and PyMuPDF's `*.onnx` AI models / `*.lib` are deleted after PyInstaller (unused; ~50 MB). The app only uses PyMuPDF to open/merge/save PDFs and read a template's page/image size.
- PyInstaller logs to stderr; build.ps1 uses `$ErrorActionPreference="Continue"` and checks exit codes.

## Architecture (converter.py) — AutoCAD only, no built-in renderer
- `convert_file()`: `resolve_acad()` (`find_autocad()`, TrueView excluded; none → error) → one ASCII-path copy of the drawing → run 1 `DXFOUT` → ezdxf reads it → `_detect()` → run 2 `acad_plot()` → merge with PyMuPDF.
- Frame detection: `collect_candidates()` (INSERT bboxes + axis-aligned closed LWPOLYLINE rects; INSERTs pre-filtered by block-definition size) → `pick_frames()` (explicit block > template block > template ratio/size > repeated sheet size `_pick_repeated` > count × area) → `order_frames()` (rows by center y, tol 0.5 × frame height, then x).
- Order: `read_numbers()` takes the DWG NO. (`DWG_NO` regex, whole string) from the title-block zone (right half, bottom quarter); `number_key()` sorts by the sheet-number parts before the project number (stray prefixes like SYIP001 / SKOS003 keep their place). Frames without a number go last, in position order.
- `acad_plot()`: one LISP `(command "_.-PLOT" ...)` per frame (window coords, `DWG To PDF.pc3`, canonical media name first, English display name as retry; `monochrome.ctb`/`acad.ctb`). `run_acad()` polls the process: progress from the page PDFs appearing, cancel kills accoreconsole (`Cancelled`).
- `AUTOPDF.exe --convert <dwg> [out.pdf] [--log file]` runs the same conversion without a window (automated tests; never opens the PDF).

## Deliberate fixes / gotchas — keep them
- LISP is written directly into the `.scr` — never `(load "x.lsp")` from the temp dir: SECURELOAD cancels it ("파일 로드 취소됨"). Don't change SECURELOAD (persistent user setting).
- `acad_plot()` runs `UCS World` before plotting: -PLOT window points are read in the current UCS, frame boxes are world coordinates (harness drawings were saved with a moved UCS origin → every page shifted).
- Missing pages after the PLOT batch (AutoCAD stopped mid-batch once: 56 of 138) are re-plotted in a fresh session (2 retries); still missing → error, no partial PDF is saved.
- accoreconsole gets ASCII-only temp paths (`workdir()`), because the user's paths contain Korean and spaces.
- Verified on AutoCAD LT 2025 with 8 real drawings (schematics 119/138/32/60/120 frames, harness 52/77/83). Texts AutoCAD itself does not plot: pure-white text, and SHX text whose font is missing (`kordansun.shx` is not shipped with LT 2025) — not app bugs.

## Testing
- No unit tests. Convert real drawings and compare with the DWG: page count, drawing-number order read back from each page, and for every text in each frame whether pixels are drawn at its place (AutoCAD PDFs keep SHX text as comment annotations; Korean TrueType text extracts garbled but prints correctly).
- CLI: `python app.py --convert <drawing> [out.pdf] [--log file]` (or the installed `AUTOPDF.exe --convert ...`).
