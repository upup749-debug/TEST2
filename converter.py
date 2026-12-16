"""DWG/DXF -> PDF converter core (AutoCAD / AutoCAD LT only).

An installed AutoCAD (accoreconsole.exe) exports a DXF that is read with ezdxf to
find the drawing frames (도면틀) and their drawing numbers; then AutoCAD plots
every frame with "DWG To PDF.pc3" and the pages are merged into one PDF.

Frames are found automatically, by block name, or by a template file (DWG/DXF of
the frame, or an image/PDF of it). Page order: drawing number from the title
block, then left -> right, top -> bottom.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional
import sys

import ezdxf
from ezdxf import bbox, recover
from ezdxf.math import BoundingBox2d, Vec2
import pymupdf as fitz

Log = Callable[[str], None]
Progress = Callable[[int, int], None]
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

# Paper sizes in mm (landscape) and AutoCAD "DWG To PDF.pc3" media names
PAPERS = {
    "A4": (297.0, 210.0),
    "A3": (420.0, 297.0),
    "A2": (594.0, 420.0),
    "A1": (841.0, 594.0),
    "A0": (1189.0, 841.0),
}
ACAD_MEDIA = {  # canonical (language independent), display name (English)
    "A4": ("ISO_full_bleed_A4_(297.00_x_210.00_MM)", "ISO full bleed A4 (297.00 x 210.00 MM)"),
    "A3": ("ISO_full_bleed_A3_(420.00_x_297.00_MM)", "ISO full bleed A3 (420.00 x 297.00 MM)"),
    "A2": ("ISO_full_bleed_A2_(594.00_x_420.00_MM)", "ISO full bleed A2 (594.00 x 420.00 MM)"),
    "A1": ("ISO_full_bleed_A1_(841.00_x_594.00_MM)", "ISO full bleed A1 (841.00 x 594.00 MM)"),
    "A0": ("ISO_full_bleed_A0_(841.00_x_1189.00_MM)", "ISO full bleed A0 (841.00 x 1189.00 MM)"),
}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".gif", ".pdf"}


class Cancelled(Exception):
    pass


@dataclass
class Options:
    color_mode: str = "mono"        # "mono" (monochrome.ctb) | "color" (acad.ctb)
    paper: str = "A3"               # key of PAPERS | "frame"
    frame_block: str = ""           # "" = auto detect, else block name
    template: str = ""              # frame template file (dwg/dxf/jpg/png/pdf)
    timeout_s: int = 3600
    sort_by_number: bool = True     # drawing number (title block DWG NO.) first, then position
    save_mode: str = "merged"       # "merged" (one PDF) | "split" (one PDF per drawing number) | "both"


@dataclass
class Frame:
    box: BoundingBox2d
    name: str = ""
    number: str = ""                # drawing number read from the title block

    @property
    def size(self) -> Vec2:
        return self.box.size

    @property
    def ratio(self) -> float:
        return self.size.x / self.size.y if self.size.y else 0.0


@dataclass
class Template:
    ratio: float                    # width / height
    size: Optional[Vec2] = None     # drawing units (only for DWG/DXF templates)
    block: str = ""                 # frame block name (only for DWG/DXF templates)
    tol: float = 0.015              # ratio tolerance

    def describe(self) -> str:
        s = f"비율 {self.ratio:.3f}"
        if self.size:
            s += f", 크기 {self.size.x:.0f}x{self.size.y:.0f}"
        if self.block:
            s += f", 블록 '{self.block}'"
        return s


# =========================================================================== paths
def resource_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent


def _ascii_base() -> Path:
    """accoreconsole chokes on non-ASCII / space paths: pick a safe base dir."""
    t = Path(tempfile.gettempdir())
    s = str(t)
    if s.isascii() and " " not in s:
        return t
    pub = Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "AUTOPDF_tmp"
    pub.mkdir(parents=True, exist_ok=True)
    return pub


@contextmanager
def workdir():
    d = _ascii_base() / f"autopdf_{uuid.uuid4().hex[:10]}"
    d.mkdir(parents=True)
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _lisp_path(p: Path) -> str:
    return str(p).replace("\\", "/")


# =========================================================================== AutoCAD
def find_autocad() -> list[Path]:
    """Installed AutoCAD / AutoCAD LT (accoreconsole.exe), newest first.
    DWG TrueView also ships accoreconsole but cannot PLOT/LISP -> excluded."""
    found: dict[str, Path] = {}
    roots = {os.environ.get("ProgramW6432", r"C:\Program Files"), r"C:\Program Files"}
    for r in roots:
        base = Path(r) / "Autodesk"
        if base.is_dir():
            for p in base.glob("*/accoreconsole.exe"):
                found[str(p).lower()] = p
    try:  # registry: HKLM\SOFTWARE\Autodesk\AutoCAD\Rxx.x\ACAD-xxxx:xxx\AcadLocation
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Autodesk\AutoCAD") as k:
            for i in range(winreg.QueryInfoKey(k)[0]):
                rel = winreg.EnumKey(k, i)
                with winreg.OpenKey(k, rel) as kr:
                    for j in range(winreg.QueryInfoKey(kr)[0]):
                        prod = winreg.EnumKey(kr, j)
                        try:
                            with winreg.OpenKey(kr, prod) as kp:
                                loc, _ = winreg.QueryValueEx(kp, "AcadLocation")
                            p = Path(loc) / "accoreconsole.exe"
                            if p.exists():
                                found[str(p).lower()] = p
                        except OSError:
                            pass
    except OSError:
        pass
    res = [p for p in found.values() if "trueview" not in p.parent.name.lower().replace(" ", "")]
    return sorted(res, key=lambda p: p.parent.name, reverse=True)


def resolve_acad() -> Path:
    found = find_autocad()
    if not found:
        raise RuntimeError("설치된 AutoCAD / AutoCAD LT를 찾지 못했습니다. (DWG TrueView는 출력 불가)")
    return found[0]


def run_acad(exe: Path, dwg: Path, lisp: str, wd: Path, timeout: int,
             tick: Optional[Callable[[], None]] = None,
             cancelled: Callable[[], bool] = lambda: False) -> None:
    """Run one accoreconsole session. `tick` is called about once a second while it
    runs; `cancelled()` returning True kills AutoCAD and raises Cancelled."""
    # LISP goes straight into the script: (load "x.lsp") from the temp dir is
    # cancelled by SECURELOAD (untrusted location) on AutoCAD/LT 2025.
    scr = wd / f"job_{uuid.uuid4().hex[:6]}.scr"
    scr.write_text(lisp, encoding="ascii")
    proc = subprocess.Popen(
        [str(exe), "/i", str(dwg), "/s", str(scr)], cwd=str(wd),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )
    end = time.monotonic() + timeout
    try:
        while proc.poll() is None:
            if cancelled():
                raise Cancelled("사용자가 취소했습니다.")
            if time.monotonic() > end:
                raise RuntimeError("AutoCAD 작업 시간이 초과되었습니다.")
            if tick:
                tick()
            time.sleep(0.5)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


LISP_HEAD = """(setvar "CMDECHO" 0)(setvar "FILEDIA" 0)(setvar "CMDDIA" 0)
(setvar "BACKGROUNDPLOT" 0)(setvar "OSMODE" 0)(setvar "EXPERT" 5)
"""


def acad_dxfout(exe: Path, dwg: Path, out: Path, wd: Path, timeout: int,
                cancelled: Callable[[], bool] = lambda: False) -> Path:
    lisp = LISP_HEAD + f'(command "_.DXFOUT" "{_lisp_path(out)}" "_V" "2013" "16")\n'
    run_acad(exe, dwg, lisp, wd, timeout, cancelled=cancelled)
    if not out.exists() or out.stat().st_size == 0:
        raise RuntimeError("AutoCAD에서 도면을 열지 못했습니다 (DXF 내보내기 실패).")
    return out


def _acad_paper(frame: Frame, opts: Options) -> str:
    if opts.paper in ACAD_MEDIA:
        return opts.paper
    # "frame": smallest ISO sheet that holds the frame at 1 unit = 1 mm
    big, small = max(frame.size.x, frame.size.y), min(frame.size.x, frame.size.y)
    for k in ("A4", "A3", "A2", "A1", "A0"):
        w, h = PAPERS[k]
        if big <= w * 1.02 and small <= h * 1.02:
            return k
    return "A0"


def acad_plot(exe: Path, dwg: Path, frames: list[Frame], opts: Options, wd: Path,
              log: Log, progress: Optional[Progress] = None,
              cancelled: Callable[[], bool] = lambda: False,
              use_display_name=False, tag: str = "a") -> list[Path]:
    """Plot every frame (window) to its own PDF in one AutoCAD session.
    `tag` keeps the file names of separate sessions (retries) apart."""
    ctb = "monochrome.ctb" if opts.color_mode == "mono" else "acad.ctb"
    # -PLOT window points are read in the CURRENT UCS, the frame boxes are world
    # coordinates (GOERTEK HARNESS was saved with UCS origin 2727,-5480 -> every page
    # shifted). Switch to World first; the copy is never saved.
    outs, lines = [], [LISP_HEAD, '(command "_.UCS" "_W")\n']
    for i, f in enumerate(frames, 1):
        out = wd / f"page_{tag}{i:04d}.pdf"
        outs.append(out)
        key = _acad_paper(f, opts)
        media = ACAD_MEDIA[key][1 if use_display_name else 0]
        portrait = f.size.y > f.size.x
        if key == "A0":  # A0 media is defined portrait
            portrait = not portrait
        orient = "_P" if portrait else "_L"
        (x1, y1), (x2, y2) = f.box.extmin, f.box.extmax
        lines.append(
            f'(command "_.-PLOT" "_Y" "" "DWG To PDF.pc3" "{media}" "_M" "{orient}" "_N" '
            f'"_W" (list {x1:.6f} {y1:.6f}) (list {x2:.6f} {y2:.6f}) "_F" "_C" "_Y" "{ctb}" '
            f'"_Y" "_A" "{_lisp_path(out)}" "_N" "_Y")\n'
        )
    total, shown = len(frames), [0]

    def tick():  # pages appear one by one while AutoCAD plots
        done = sum(1 for o in outs[shown[0]:] if o.exists()) + shown[0]
        if done > shown[0]:
            step = max(1, total // 10)
            if done // step > shown[0] // step or done == total:
                log(f"  PLOT {done}/{total}장")
            shown[0] = done
            if progress:
                progress(done, total)

    run_acad(exe, dwg, "".join(lines), wd, opts.timeout_s, tick=tick, cancelled=cancelled)
    tick()
    return outs


# =========================================================================== DXF
def load_dxf(path: Path, log: Log):
    try:
        return ezdxf.readfile(str(path))
    except Exception:
        log("  일반 읽기 실패 → 복구 모드로 다시 읽는 중...")
        doc, auditor = recover.readfile(str(path))
        if auditor.has_errors:
            log(f"  복구 모드: 오류 {len(auditor.errors)}건 무시")
        return doc


def open_doc(src: Path, wd: Path, log: Log, acad: Path, timeout: int,
             cancelled: Callable[[], bool] = lambda: False, dwg_copy: Optional[Path] = None):
    """ezdxf document of src. A DWG is exported to DXF by AutoCAD; pass dwg_copy
    when an ASCII-path copy of src already exists."""
    if src.suffix.lower() == ".dxf":
        log("  DXF 읽는 중...")
        return load_dxf(src, log)
    sub = wd / uuid.uuid4().hex[:6]
    sub.mkdir()
    if dwg_copy is None:
        dwg_copy = sub / "src.dwg"
        shutil.copyfile(src, dwg_copy)
    log("  AutoCAD로 도면 분석용 DXF 내보내는 중...")
    dxf = acad_dxfout(acad, dwg_copy, sub / "src.dxf", sub, timeout, cancelled)
    log("  DXF 읽는 중...")
    return load_dxf(dxf, log)


# =========================================================================== frames
def _rel_eq(a: float, b: float, tol=0.02) -> bool:
    return abs(a - b) <= tol * max(abs(a), abs(b), 1e-9)


def _is_sheet_aspect(w: float, h: float) -> bool:
    if w <= 0 or h <= 0:
        return False
    r = max(w, h) / min(w, h)
    return 1.25 <= r <= 1.65


def list_block_candidates(doc) -> list[tuple[str, int]]:
    cnt: dict[str, int] = {}
    for e in doc.modelspace().query("INSERT"):
        cnt[e.dxf.name] = cnt.get(e.dxf.name, 0) + 1
    return sorted(cnt.items(), key=lambda x: -x[1])


def collect_candidates(doc, cache: bbox.Cache) -> list[Frame]:
    """Every INSERT and closed rectangle in modelspace, as a box."""
    msp = doc.modelspace()
    out: list[Frame] = []
    inserts = list(msp.query("INSERT"))

    # quick size estimate per block definition -> skip small symbols (big speed-up)
    blk_size: dict[str, float] = {}
    for name in {i.dxf.name for i in inserts}:
        try:
            ext = bbox.extents(doc.blocks.get(name), cache=cache)
            blk_size[name] = max(ext.size.x, ext.size.y) if ext.has_data else 0.0
        except Exception:
            blk_size[name] = -1.0  # unknown -> always check exactly

    def est(i) -> float:
        s = blk_size.get(i.dxf.name, -1.0)
        if s < 0:
            return float("inf")
        return s * max(abs(i.dxf.get("xscale", 1)), abs(i.dxf.get("yscale", 1)))

    biggest = max((est(i) for i in inserts if est(i) != float("inf")), default=0.0)
    for ins in inserts:
        if est(ins) < 0.15 * biggest:
            continue
        try:
            ext = bbox.extents([ins], cache=cache)
        except Exception:
            continue
        if ext.has_data:
            out.append(Frame(BoundingBox2d([Vec2(ext.extmin), Vec2(ext.extmax)]), ins.dxf.name))
    for pl in msp.query("LWPOLYLINE"):
        pts = [Vec2(p) for p in pl.get_points("xy")]
        if len(pts) == 5 and pts[0].isclose(pts[-1]):
            pts = pts[:4]
        if len(pts) != 4 or not (pl.closed or len(pl) == 5):
            continue
        xs, ys = {round(p.x, 6) for p in pts}, {round(p.y, 6) for p in pts}
        if len(xs) == 2 and len(ys) == 2:  # axis aligned rectangle
            out.append(Frame(BoundingBox2d(pts), "(사각형 폴리선)"))
    return out


def read_template(path: Path, opts: Options, log: Log) -> Template:
    ext = path.suffix.lower()
    if ext in IMAGE_EXT:
        if ext == ".pdf":
            with fitz.open(str(path)) as d:
                r = d[0].rect
                w, h = r.width, r.height
        else:
            pm = fitz.Pixmap(str(path))
            w, h = pm.width, pm.height
        t = Template(ratio=w / h, tol=0.05)
        log(f"  도면틀(이미지/PDF) 기준: {t.describe()}")
        return t
    with workdir() as wd:
        doc = open_doc(path, wd, log, resolve_acad(), opts.timeout_s)
        cache = bbox.Cache()
        ext_all = bbox.extents(doc.modelspace(), cache=cache)
        if not ext_all.has_data:
            raise RuntimeError("도면틀 파일이 비어 있습니다.")
        size = Vec2(ext_all.size)
        block = ""
        # biggest INSERT that covers (almost) the whole template = frame block
        best = 0.0
        for c in collect_candidates(doc, cache):
            if c.name.startswith("("):
                continue
            a = c.size.x * c.size.y
            if a > best and a >= 0.8 * size.x * size.y:
                best, block = a, c.name
                size = c.size
        t = Template(ratio=size.x / size.y, size=size, block=block)
        log(f"  도면틀(도면 파일) 기준: {t.describe()}")
        return t


def _dedupe(frames: list[Frame]) -> list[Frame]:
    out: list[Frame] = []
    for f in sorted(frames, key=lambda f: -f.size.x * f.size.y):
        c = f.box.center
        if any(o.box.inside(c) and _rel_eq(o.size.x, f.size.x, 0.05) for o in out):
            continue
        out.append(f)
    return out


def _group_by_size(cands: list[Frame]) -> list[list[Frame]]:
    groups: list[list[Frame]] = []
    for c in sorted(cands, key=lambda f: -f.size.x * f.size.y):
        for g in groups:
            s = g[0].size
            if _rel_eq(s.x, c.size.x) and _rel_eq(s.y, c.size.y):
                g.append(c)
                break
        else:
            groups.append([c])
    return groups


def _pick_repeated(groups: list[list[Frame]]) -> Optional[list[Frame]]:
    """A sheet set = one frame size used again and again. Prefer it over a single big
    rectangle elsewhere in the drawing (SKOS: one 3250x4699 revision/IO-map box beat
    60 A3 frame blocks on count x area). A group counts as repeated with 2+ block
    inserts or 3+ rectangles, and must cover >= 20% of the biggest single box's area."""
    uniq = [_dedupe(g) for g in groups]
    area = lambda u: u[0].size.x * u[0].size.y
    rep = [u for u in uniq if len(u) >= 3 or (len(u) == 2 and not u[0].name.startswith("("))]
    if not rep:
        return None
    top = max(area(u) for u in rep)
    best = max(rep, key=lambda u: len(u) * area(u) if area(u) >= 0.05 * top else -1)
    single = max((area(u) for u in uniq if len(u) == 1), default=0.0)
    return best if len(best) * area(best) >= 0.2 * single else None


def pick_frames(cands: list[Frame], opts: Options, tmpl: Optional[Template], log: Log) -> list[Frame]:
    # 1) explicit block name
    if opts.frame_block:
        sel = [c for c in cands if c.name.lower() == opts.frame_block.lower()]
        if not sel:
            raise RuntimeError(f"블록 '{opts.frame_block}'을(를) 모델공간에서 찾지 못했습니다.")
        return _dedupe(sel)
    # 2) template: same block name
    if tmpl and tmpl.block:
        sel = [c for c in cands if c.name.lower() == tmpl.block.lower()]
        if sel:
            log(f"  도면틀 블록 '{tmpl.block}' 사용 위치로 찾음")
            return _dedupe(sel)
    # 3) shape filter
    if tmpl:
        cands = [c for c in cands if c.size.y > 0 and abs(c.ratio - tmpl.ratio) <= tmpl.tol * tmpl.ratio]
        if tmpl.size:
            exact = [c for c in cands if _rel_eq(c.size.x, tmpl.size.x) and _rel_eq(c.size.y, tmpl.size.y)]
            if exact:
                log("  도면틀과 같은 크기의 틀로 찾음")
                return _dedupe(exact)
    else:
        cands = [c for c in cands if _is_sheet_aspect(c.size.x, c.size.y)]
    if not cands:
        return []
    groups = _group_by_size(cands)
    rep = _pick_repeated(groups)
    if rep:
        return rep
    max_area = max(g[0].size.x * g[0].size.y for g in groups)

    def score(g):
        g = _dedupe(g)
        area = g[0].size.x * g[0].size.y
        if area < 0.05 * max_area:  # title-block cells, symbols ...
            return -1
        return len(g) * area

    return _dedupe(max(groups, key=score))


def order_frames(frames: list[Frame]) -> list[Frame]:
    """Left -> right inside a row, rows from top to bottom."""
    if not frames:
        return frames
    tol = 0.5 * min(f.size.y for f in frames)
    rows: list[list[Frame]] = []
    for f in sorted(frames, key=lambda f: -f.box.center.y):
        if rows and abs(rows[-1][0].box.center.y - f.box.center.y) <= tol:
            rows[-1].append(f)
        else:
            rows.append([f])
    return [f for r in rows for f in sorted(r, key=lambda f: f.box.center.x)]


# Drawing number, e.g. "001-00000-0" or "BOIP002-30013-0". The middle part needs
# 3+ digits so dates like 2025-06-02 never match. Whole-string match only, so
# references such as "FROM. BOIP002-30012-0(B7)" are ignored.
DWG_NO = re.compile(r"[A-Za-z]*\d{2,}-\d{3,}-\d+(?:-\d+)*")
TITLE_ZONE = (0.5, 0.25)  # title block = right half, bottom quarter of the frame


def _texts(doc):
    """(text, point) of every TEXT/MTEXT and block attribute in modelspace."""
    for e in doc.modelspace():
        t = e.dxftype()
        try:
            if t == "TEXT":
                yield e.dxf.text, Vec2(e.dxf.insert)
            elif t == "MTEXT":
                yield e.plain_text(), Vec2(e.dxf.insert)
            elif t == "INSERT":
                for a in e.attribs:
                    yield a.dxf.text, Vec2(a.dxf.insert)
        except Exception:
            continue


def read_numbers(doc, frames: list[Frame]) -> int:
    """Store each frame's drawing number (title-block zone). Returns how many were found.
    When a zone holds several numbers, the one closest to where the other frames
    have theirs wins (title blocks share one layout)."""
    per: list[list[tuple[str, Vec2]]] = [[] for _ in frames]
    for s, p in _texts(doc):
        s = (s or "").strip()
        if not DWG_NO.fullmatch(s):
            continue
        for i, f in enumerate(frames):
            mn, sz = f.box.extmin, f.size
            rx, ry = (p.x - mn.x) / sz.x, (p.y - mn.y) / sz.y
            if TITLE_ZONE[0] <= rx <= 1 and 0 <= ry <= TITLE_ZONE[1]:
                per[i].append((s, Vec2(rx, ry)))
                break
    sure = sorted((c[0][1] for c in per if len(c) == 1), key=lambda v: (v.x, v.y))
    ref = sure[len(sure) // 2] if sure else Vec2(0.85, 0.05)
    n = 0
    for f, c in zip(frames, per):
        if c:
            f.number = min(c, key=lambda x: (x[1] - ref).magnitude)[0]
            n += 1
    return n


def number_key(s: str) -> tuple:
    """Sort by sheet number: the parts after the project number
    (xxx001-00000-0 < xxx001-00001-0 < xxx001-30000-0), then project number, then
    letters. Sheets copied in from another job keep their place in the sequence:
    GTIP001-33006-0, SYIP001-33007-0, GTIP001-33011-0 and
    SKOS002-33008-0, SKOS003-40000-0, SKOS002-50000-0."""
    nums = [int(p) for p in re.findall(r"\d+", s)]
    return tuple(nums[1:]), nums[:1], s.upper()


def order_by_number(frames: list[Frame]) -> list[Frame]:
    """Frames with a drawing number in number order (ties: position order),
    then frames without one in position order. `frames` must be position-ordered."""
    pos = {id(f): i for i, f in enumerate(frames)}
    numbered = sorted((f for f in frames if f.number), key=lambda f: (number_key(f.number), pos[id(f)]))
    return numbered + [f for f in frames if not f.number]


def _detect(doc, opts, template, log, cache) -> list[Frame]:
    log("  도면틀 찾는 중...")
    frames = order_frames(pick_frames(collect_candidates(doc, cache), opts, template, log))
    if frames:
        names = sorted({f.name for f in frames})
        log(f"  도면틀 {len(frames)}개 발견 (기준: {', '.join(names)}, "
            f"크기 {frames[0].size.x:.0f} x {frames[0].size.y:.0f})")
        if opts.sort_by_number:
            n = read_numbers(doc, frames)
            if n:
                frames = order_by_number(frames)
                miss = len(frames) - n
                log(f"  도면번호 {n}개 인식 → 번호 순서 ({frames[0].number} ~ {frames[n - 1].number})"
                    + (f", 번호 없는 {miss}장은 뒤에 좌→우, 위→아래 순서" if miss else ""))
            else:
                log("  도면번호를 찾지 못해 좌→우, 위→아래 순서로 출력합니다.")
        else:
            log("  좌→우, 위→아래 순서")
    return frames


# =========================================================================== main API
def convert_file(
    src: Path,
    out_pdf: Path,
    opts: Options,
    log: Log,
    progress: Optional[Progress] = None,
    cancelled: Callable[[], bool] = lambda: False,
    template: Optional[Template] = None,
) -> int:
    acad = resolve_acad()
    log(f"  AutoCAD: {acad.parent.name}")
    with workdir() as wd:
        # one ASCII-path copy serves both AutoCAD runs (DXFOUT and PLOT)
        dwg = wd / ("plot" + src.suffix.lower())
        shutil.copyfile(src, dwg)
        doc = open_doc(src, wd, log, acad, opts.timeout_s, cancelled, dwg_copy=dwg)
        frames = _detect(doc, opts, template, log, bbox.Cache())
        del doc
        if not frames:
            raise RuntimeError("도면틀을 찾지 못했습니다. '도면틀 블록' 또는 '도면틀 파일'을 지정해 보세요.")
        log(f"  AutoCAD PLOT 실행 중 ({len(frames)}장)...")
        display = False
        outs = acad_plot(acad, dwg, frames, opts, wd, log, progress, cancelled, tag="a")
        if not any(o.exists() for o in outs):
            log("  용지 이름을 바꿔 다시 출력합니다...")
            display = True
            outs = acad_plot(acad, dwg, frames, opts, wd, log, progress, cancelled,
                             use_display_name=True, tag="b")
        if not any(o.exists() for o in outs):
            raise RuntimeError("AutoCAD에서 PDF가 생성되지 않았습니다.")
        # AutoCAD sometimes stops in the middle of a long batch (seen: 56 of 138 pages):
        # plot only the missing frames again in a fresh session
        for attempt in (1, 2):
            missing = [i for i, o in enumerate(outs) if not o.exists()]
            if not missing:
                break
            log(f"  {len(missing)}장이 출력되지 않아 다시 PLOT 합니다 ({attempt}차)...")
            redo = acad_plot(acad, dwg, [frames[i] for i in missing], opts, wd, log, None, cancelled,
                             use_display_name=display, tag=f"r{attempt}")
            for i, o in zip(missing, redo):
                outs[i] = o
        missing = [i for i, o in enumerate(outs) if not o.exists()]
        if missing:
            raise RuntimeError(
                f"{len(missing)}장을 AutoCAD가 출력하지 못했습니다 (PDF를 저장하지 않음): " +
                ", ".join(frames[i].number or f"{i + 1}번째 도면틀" for i in missing[:10]))
        bad = [i for i, o in enumerate(outs) if _page_count(o) != 1]
        if bad:
            raise RuntimeError(f"PLOT 결과가 올바르지 않습니다 ({len(bad)}장).")
        if opts.save_mode in ("split", "both"):
            folder = split_dir(out_pdf)
            names = split_names(frames, src.stem)
            folder.mkdir(parents=True, exist_ok=True)
            for o, name in zip(outs, names):
                shutil.copyfile(o, folder / name)
            log(f"  개별 저장: {folder} ({len(names)}개)")
        if opts.save_mode in ("merged", "both"):
            pdf = fitz.open()
            for o in outs:
                with fitz.open(str(o)) as one:
                    pdf.insert_pdf(one)
            out_pdf.parent.mkdir(parents=True, exist_ok=True)
            pdf.save(str(out_pdf), garbage=3, deflate=True)
            pdf.close()
        return len(outs)


def _page_count(p: Path) -> int:
    with fitz.open(str(p)) as d:
        return d.page_count


def split_dir(out_pdf: Path) -> Path:
    """Folder of the per-drawing PDFs: next to the merged PDF, named like it."""
    return out_pdf.parent / out_pdf.stem


_BAD_CHARS = re.compile(r'[\\/:*?"<>|]')


def split_names(frames: list[Frame], stem: str) -> list[str]:
    """File name per page: the drawing number (Code / DWG NO.), e.g. GTIP001-61204-0.pdf.
    Frames without a number: <drawing name>_<page>.pdf. Repeated numbers get _2, _3 ..."""
    seen: dict[str, int] = {}
    out = []
    for i, f in enumerate(frames, 1):
        base = _BAD_CHARS.sub("_", f.number) if f.number else f"{stem}_{i:03d}"
        k = base.upper()
        seen[k] = seen.get(k, 0) + 1
        out.append(f"{base}.pdf" if seen[k] == 1 else f"{base}_{seen[k]}.pdf")
    return out


def load_template(path: str, opts: Options, log: Log) -> Optional[Template]:
    return read_template(Path(path), opts, log) if path else None


def scan_blocks(src: Path, opts: Options, log: Log) -> list[tuple[str, int]]:
    with workdir() as wd:
        return list_block_candidates(open_doc(src, wd, log, resolve_acad(), opts.timeout_s))
