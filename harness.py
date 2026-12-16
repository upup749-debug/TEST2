"""Harness drawing inspection: 부품 LIST (parts list) vs. the drawing body.

Per drawing frame:
- 부품 LIST rows are read from the lower right of the frame (품명 / 사양 / 수량 columns).
  CABLE rows are skipped.
- CONNECTOR: its 사양 must appear as a table header in the body exactly 수량 times
  (e.g. SMP-03V-NC, 수량 5 -> five connector tables headed SMP-03V-NC).
- TERMINAL (and any other 품명): only the 사양 is compared -> some body table header
  must carry it (PENHOLE matches "PENHOLE (CE005010)").
- Every body table header (the cell left of "탈피길이") must belong to a 부품 LIST row,
  otherwise it is reported as missing from the 부품 LIST.
Texts are read from the DWG (via AutoCAD DXFOUT): the PDF text layer of these drawings
is unreliable (italic SHX/TrueType fonts extract garbled).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from ezdxf import bbox
from ezdxf.math import Vec2

import converter as conv

STRIP = "탈피길이"
SKIP_KINDS = {"CABLE"}
ROW_TOL = 0.006          # same row: |dy| <= ROW_TOL x frame height
BOM_ZONE = (0.5, 0.45)   # parts list lives in the right half, lower 45 % of the frame


@dataclass
class BomRow:
    kind: str        # 품명
    spec: str        # 사양
    qty: Optional[int]


@dataclass
class Sheet:
    number: str
    title: str
    bom: list[BomRow] = field(default_factory=list)
    headers: list[str] = field(default_factory=list)   # body table headers
    issues: list[str] = field(default_factory=list)
    checked: list[str] = field(default_factory=list)   # what passed, for the detail view

    @property
    def ok(self) -> bool:
        return not self.issues and bool(self.bom)

    @property
    def status(self) -> str:
        if not self.bom:
            return "부품 LIST 없음"
        return "통과" if not self.issues else "불합격"


def norm(s: str) -> str:
    """Compare key: upper case, no spaces, unified dashes, no trailing dots."""
    s = (s or "").upper().replace("‐", "-").replace("–", "-").replace("−", "-")
    s = re.sub(r"[①-⓿❶-➓]", "", s)   # callout marks: ① 55100-0670
    s = re.sub(r"\s+", "", s)
    return s.rstrip(".")


def _rel_texts(doc, frame) -> list[tuple[float, float, str]]:
    """(rx, ry, text) of every TEXT/MTEXT inside the frame, frame-relative 0..1."""
    mn, sz = frame.box.extmin, frame.size
    out = []
    for e in doc.modelspace().query("TEXT MTEXT"):
        try:
            s = e.plain_text()   # TEXT: drops %%U / %%D codes, MTEXT: drops formatting
            p = Vec2(e.dxf.insert)
        except Exception:
            continue
        s = (s or "").replace("\n", " ").strip()
        if s and frame.box.inside(p):
            out.append(((p.x - mn.x) / sz.x, (p.y - mn.y) / sz.y, s))
    return out


def _rows(items, tol):
    rows: list[list] = []
    for it in sorted(items, key=lambda t: -t[1]):
        if rows and abs(rows[-1][0][1] - it[1]) <= tol:
            rows[-1].append(it)
        else:
            rows.append([it])
    return [sorted(r, key=lambda t: t[0]) for r in rows]


KIND_RE = re.compile(r"[A-Z][A-Z0-9 .\-/&()]{2,}")   # 품명 like CONNECTOR, TERMINAL, STUD


def _bom(texts) -> tuple[list[BomRow], set[int]]:
    """Parts list rows + ids of the texts that belong to it (excluded from the body)."""
    # usually lower right (BOM_ZONE); some sheets put a "Parts List" mid-frame -> fall back to all
    anchors = []
    for zone in ([t for t in texts if t[0] >= BOM_ZONE[0] and t[1] <= BOM_ZONE[1]], texts):
        anchors = [t for t in zone if norm(t[2]) in {"CONNECTOR", "TERMINAL", "CABLE"}]
        if anchors:
            break
    if not anchors:
        return [], set()
    col = sorted(a[0] for a in anchors)[len(anchors) // 2]           # 품명 column x
    kinds = [t for t in zone if abs(t[0] - col) <= 0.012 and KIND_RE.fullmatch(t[2].strip().upper())]
    rows, used = [], set()
    for k in sorted(kinds, key=lambda t: -t[1]):
        same = sorted((t for t in zone if abs(t[1] - k[1]) <= ROW_TOL and t[0] > k[0] + 0.005),
                      key=lambda t: t[0])
        if not same:
            continue
        spec = same[0][2]
        qty = next((int(m.group(1)) for t in same[1:]
                    if (m := re.fullmatch(r"(\d+)\s*(?:EA)?", t[2].strip(), re.I))), None)   # 5 / 3EA
        rows.append(BomRow(k[2].strip().upper(), spec.strip(), qty))
        used.update(id(t) for t in [k, *same])
    return rows, used


def _headers(body) -> list[str]:
    """Table headers of the body: the text just left of a '탈피길이' cell in the same row
    (only part-number-like texts: Korean column titles such as 넘버링 are skipped)."""
    out = []
    for s in (t for t in body if norm(t[2]) == STRIP):
        left = [t for t in body if abs(t[1] - s[1]) <= ROW_TOL and t[0] < s[0] and norm(t[2]) != STRIP]
        if left:
            h = max(left, key=lambda t: t[0])[2].strip()
            if re.search(r"[A-Za-z0-9]", h):
                out.append(h)
    return out


def _cable_count(texts) -> int:
    """Number of cables made from this sheet: sum of the CABLE LIST 수량 column (default 1).
    One drawing often serves several cables (EFU1~9A POW: 9 rows of 1 -> parts x 9)."""
    heads = [t for t in texts if t[0] < 0.5 and norm(t[2]) == "수량"]
    if not heads:
        return 1
    h = max(heads, key=lambda t: t[1])
    vals = [int(t[2]) for t in texts
            if abs(t[0] - h[0]) <= 0.015 and t[1] < h[1] - 0.02 and re.fullmatch(r"\d+", t[2].strip())]
    return max(1, sum(vals))


def _title(texts) -> str:
    top = [t for t in texts if t[1] >= 0.85 and t[0] <= 0.6 and len(t[2].strip()) > 3]
    return max(top, key=lambda t: t[1])[2].strip().lstrip("◆").strip() if top else ""


def check_sheet(number: str, texts) -> Sheet:
    bom, used = _bom(texts)
    body = [t for t in texts if id(t) not in used]
    sh = Sheet(number=number, title=_title(texts), bom=bom, headers=_headers(body))
    words = [norm(t[2]) for t in body]
    sets = _cable_count(texts)
    # CONNECTOR: the same spec may be split over several 부품 LIST rows -> add them up
    conn: dict[str, tuple[str, Optional[int]]] = {}
    for r in bom:
        if r.kind == "CONNECTOR":
            k = norm(r.spec)
            spec, q = conn.get(k, (r.spec, 0))
            conn[k] = (spec, None if q is None or r.qty is None else q + r.qty)
    for key, (spec, qty) in conn.items():
        n = sum(1 for w in words if w == key)
        if qty is None:
            sh.issues.append(f"CONNECTOR {spec}: 부품 LIST 수량이 비어 있음 (도면 {n}개)")
        elif n == qty:
            sh.checked.append(f"CONNECTOR {spec}: {qty}개 일치")
        elif sets > 1 and n * sets == qty:
            sh.checked.append(f"CONNECTOR {spec}: 도면 {n}개 × 케이블 {sets}개 = {qty}개 일치")
        else:
            what = "도면에 없음" if not n else f"도면에는 {n}개"
            per = f" (케이블 {sets}개 → 1개당 {qty // sets}개)" if sets > 1 and qty % sets == 0 else ""
            sh.issues.append(f"CONNECTOR {spec}: 부품 LIST {qty}개{per} ≠ {what}")
    # TERMINAL and others: the spec only, anywhere in the body (PENHOLE ~ "PENHOLE (CE005010)")
    for r in bom:
        if r.kind == "CONNECTOR" or r.kind in SKIP_KINDS:
            continue
        key = norm(r.spec)
        if key and any(key in w for w in words):
            sh.checked.append(f"{r.kind} {r.spec}: 사양 일치")
        else:
            sh.issues.append(f"{r.kind} {r.spec}: 도면에 없음")
    # body table headers that no 부품 LIST row explains (e.g. a different part number)
    specs = [norm(r.spec) for r in bom if r.spec]
    for h in sh.headers:
        k = norm(h)
        if not any(k == s or s in k or k in s for s in specs):
            sh.issues.append(f"도면의 '{h}': 부품 LIST에 없음")
    return sh


def inspect(src: Path, opts: conv.Options, log: Callable[[str], None],
            template: Optional[conv.Template] = None,
            cancelled: Callable[[], bool] = lambda: False) -> list[Sheet]:
    acad = conv.resolve_acad()
    with conv.workdir() as wd:
        doc = conv.open_doc(src, wd, log, acad, opts.timeout_s, cancelled)
        frames = conv._detect(doc, opts, template, log, bbox.Cache())
        if not frames:
            raise RuntimeError("도면틀을 찾지 못했습니다.")
        sheets = [check_sheet(f.number or f"({i}번째 도면틀)", _rel_texts(doc, f))
                  for i, f in enumerate(frames, 1)]
    return sheets
