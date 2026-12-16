"""AUTOPDF (CAD 도면 PDF 변환기) - GUI: PDF 변환 tab + 하네스 검수 tab"""
from __future__ import annotations

import csv
import json
import os
import queue
import threading
import traceback
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import converter as conv
import harness

APP_NAME = "AUTOPDF"
APP_VERSION = "2.0.0"
ASSETS = conv.resource_dir() / "assets"
_APPDATA = Path(os.environ.get("APPDATA", Path.home()))
CFG_PATH = _APPDATA / "AUTOPDF" / "settings.json"
OLD_CFG = _APPDATA / "CadPdfConverter" / "settings.json"  # pre-1.0 test builds

COLOR_MODES = {"흑백 (monochrome.ctb)": "mono", "컬러 (acad.ctb)": "color"}
PAPER_MODES = {"A3": "A3", "A4": "A4", "A2": "A2", "A1": "A1", "도면틀 크기에 맞는 용지": "frame"}
SAVE_MODES = {
    "하나의 PDF로 합치기": "merged",
    "도면번호별 개별 PDF": "split",
    "합친 PDF + 개별 PDF 둘 다": "both",
}
AUTO = "(자동 감지)"
FILTERS = ("전체", "통과", "불합격", "부품 LIST 없음")
DWG_TYPES = [("AutoCAD 도면 (DWG/DXF)", "*.dwg *.dxf"), ("모든 파일", "*.*")]


class FileList(ttk.Frame):
    """Drawing file list with 'select / remove / clear' buttons (used on both tabs)."""

    def __init__(self, master, app: "App", title: str):
        super().__init__(master)
        self.app = app
        box = ttk.LabelFrame(self, text=title)
        box.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(box, columns=("folder", "status"), selectmode="extended", height=6)
        self.tree.heading("#0", text="파일")
        self.tree.heading("folder", text="위치")
        self.tree.heading("status", text="상태")
        self.tree.column("#0", width=320)
        self.tree.column("folder", width=260)
        self.tree.column("status", width=120)
        sb = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=6)
        sb.pack(side="left", fill="y", pady=6)
        btns = ttk.Frame(box)
        btns.pack(side="left", fill="y", padx=6, pady=6)
        ttk.Button(btns, text="도면 선택 (DWG)...", command=self.pick).pack(fill="x", pady=2)
        ttk.Button(btns, text="선택 항목 제거", command=self.remove_selected).pack(fill="x", pady=2)
        ttk.Button(btns, text="목록 비우기", command=lambda: self.tree.delete(*self.tree.get_children())).pack(fill="x", pady=2)

    def pick(self):
        fs = filedialog.askopenfilenames(title="도면 파일 선택 (Ctrl/Shift로 여러 개, Ctrl+A로 전체)",
                                         initialdir=self.app.folder.get() or None, filetypes=DWG_TYPES)
        paths = [Path(f) for f in fs if Path(f).suffix.lower() in (".dwg", ".dxf")]
        if fs and not paths:
            messagebox.showwarning(APP_NAME, "DWG 또는 DXF 파일을 선택하세요.")
        if not paths:
            return
        self.app.folder.set(str(paths[0].parent))
        for p in paths:
            if not self.tree.exists(str(p)):
                self.tree.insert("", "end", iid=str(p), text=p.name, values=(str(p.parent), "대기"))

    def remove_selected(self):
        for i in self.tree.selection():
            self.tree.delete(i)

    def files(self) -> list[Path]:
        return [Path(i) for i in self.tree.get_children()]

    def selected(self) -> list[Path]:
        return [Path(i) for i in (self.tree.selection() or self.tree.get_children())]

    def set_status(self, key: str, text: str):
        if self.tree.exists(key):
            self.tree.set(key, "status", text)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME} {APP_VERSION} - CAD 도면 PDF 변환기")
        try:
            self.iconbitmap(default=str(ASSETS / "autopdf.ico"))
        except tk.TclError:
            pass
        self.geometry("900x860")
        self.minsize(760, 640)
        self.q: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self.cancel_flag = threading.Event()
        self.acads = conv.find_autocad()
        self.sheets: list[tuple[str, harness.Sheet]] = []   # (file name, sheet) of the last inspection

        self.folder = tk.StringVar()
        self.outdir = tk.StringVar()
        self.same_folder = tk.BooleanVar(value=True)
        self.sort_num = tk.BooleanVar(value=True)
        self.open_after = tk.BooleanVar(value=True)
        self.color = tk.StringVar(value=list(COLOR_MODES)[0])
        self.paper = tk.StringVar(value="A3")
        self.save_mode = tk.StringVar(value=list(SAVE_MODES)[0])
        self.block = tk.StringVar(value=AUTO)
        self.template = tk.StringVar()
        self.filter = tk.StringVar(value=FILTERS[0])
        self._load_settings()
        for var, allowed, default in ((self.color, COLOR_MODES, list(COLOR_MODES)[0]),
                                      (self.paper, PAPER_MODES, "A3"),
                                      (self.save_mode, SAVE_MODES, list(SAVE_MODES)[0])):
            if var.get() not in allowed:
                var.set(default)
        self._build()
        self.after(100, self._poll)
        if self.acads:
            self.write("AutoCAD 발견: " + ", ".join(p.parent.name for p in self.acads))
        else:
            self.write("✖ 설치된 AutoCAD / AutoCAD LT가 없습니다. 이 프로그램은 AutoCAD가 있는 PC에서만 사용할 수 있습니다.")
            self.run_btn.configure(state="disabled")
            self.check_btn.configure(state="disabled")
            self.after(300, lambda: messagebox.showerror(
                APP_NAME, "설치된 AutoCAD / AutoCAD LT를 찾지 못했습니다.\n"
                          "AutoCAD가 설치된 PC에서 사용하세요. (DWG TrueView로는 출력할 수 없습니다)"))

    # ------------------------------------------------------------------ UI
    def _build(self):
        head = ttk.Frame(self)
        head.pack(fill="x", padx=8, pady=(8, 0))
        try:
            self._logo = tk.PhotoImage(file=str(ASSETS / "logo.png"))
            ttk.Label(head, image=self._logo).pack(side="left")
        except tk.TclError:
            pass
        ttk.Label(head, text=APP_NAME, font=("맑은 고딕", 16, "bold"), foreground="#0530AD").pack(side="left", padx=(4, 0))
        ttk.Label(head, text="CAD 도면 → PDF 변환 · 하네스 검수", foreground="#666").pack(side="left", padx=8, pady=(6, 0))

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=8, pady=(6, 0))
        self.nb.enable_traversal()   # Ctrl+Tab switches tabs
        t1 = ttk.Frame(self.nb)
        t2 = ttk.Frame(self.nb)
        self.nb.add(t1, text="  PDF 변환  ")
        self.nb.add(t2, text="  하네스 검수  ")
        self._build_convert(t1)
        self._build_inspect(t2)

        # shared: progress, cancel, log
        run = ttk.Frame(self)
        run.pack(fill="x", padx=8, pady=4)
        self.pbar = ttk.Progressbar(run, mode="determinate")
        self.pbar.pack(side="left", fill="x", expand=True)
        self.cancel_btn = ttk.Button(run, text="취소", command=self.cancel_flag.set, state="disabled")
        self.cancel_btn.pack(side="left", padx=(6, 0))
        logf = ttk.LabelFrame(self, text="진행 기록")
        logf.pack(fill="x", padx=8, pady=(0, 8))
        self.log = tk.Text(logf, height=7, state="disabled", font=("맑은 고딕", 9))
        self.log.pack(fill="both", expand=True, padx=6, pady=6)

    def _build_convert(self, tab):
        pad = dict(padx=6, pady=4)
        self.conv_files = FileList(tab, self, "변환할 도면 파일 (DWG / DXF) - 목록의 파일을 모두 변환")
        self.conv_files.pack(fill="both", expand=True, **pad)

        frm = ttk.LabelFrame(tab, text="도면틀 (이 틀이 사용된 도면을 한 장씩 PDF로)")
        frm.pack(fill="x", **pad)
        r1 = ttk.Frame(frm)
        r1.pack(fill="x", padx=6, pady=(6, 2))
        ttk.Label(r1, text="도면틀 파일", width=11).pack(side="left")
        ttk.Entry(r1, textvariable=self.template).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(r1, text="찾아보기...", command=self.pick_template).pack(side="left")
        ttk.Button(r1, text="지우기", command=lambda: self.template.set("")).pack(side="left", padx=(4, 0))
        r2 = ttk.Frame(frm)
        r2.pack(fill="x", padx=6, pady=(2, 6))
        ttk.Label(r2, text="도면틀 블록", width=11).pack(side="left")
        self.block_cb = ttk.Combobox(r2, textvariable=self.block, values=[AUTO], width=40)
        self.block_cb.pack(side="left", padx=4)
        ttk.Button(r2, text="블록 목록 읽기", command=self.scan_blocks).pack(side="left")
        ttk.Label(frm, text="※ 도면틀 파일: 틀만 그린 DWG/DXF (권장) 또는 틀 이미지(JPG/PNG/PDF). 비워두면 자동 감지.",
                  foreground="#666").pack(anchor="w", padx=6, pady=(0, 6))

        opt = ttk.LabelFrame(tab, text="출력 옵션")
        opt.pack(fill="x", **pad)
        g = ttk.Frame(opt)
        g.pack(fill="x", padx=6, pady=6)
        ttk.Label(g, text="색상").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Combobox(g, textvariable=self.color, values=list(COLOR_MODES), state="readonly", width=20).grid(row=0, column=1, sticky="w", padx=4)
        ttk.Label(g, text="용지").grid(row=0, column=2, sticky="w", padx=(12, 0))
        ttk.Combobox(g, textvariable=self.paper, values=list(PAPER_MODES), state="readonly", width=20).grid(row=0, column=3, sticky="w", padx=4)
        ttk.Label(g, text="저장 방식").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Combobox(g, textvariable=self.save_mode, values=list(SAVE_MODES), state="readonly", width=24).grid(row=1, column=1, columnspan=2, sticky="w", padx=4)
        ttk.Label(g, text="개별 PDF: '원본이름' 폴더에 도면번호(Code) 이름으로 저장 (예: GTIP001-61204-0.pdf)",
                  foreground="#666").grid(row=2, column=0, columnspan=4, sticky="w")
        ttk.Checkbutton(g, text="도면번호 순서 우선 (예: 001-00000-0 → 001-00001-0 → 001-30000-0, 번호 없는 도면은 뒤에 좌→우, 위→아래)",
                        variable=self.sort_num).grid(row=3, column=0, columnspan=4, sticky="w", pady=(4, 0))
        ttk.Checkbutton(g, text="변환이 끝나면 PDF 열기 (개별 저장은 폴더 열기)",
                        variable=self.open_after).grid(row=4, column=0, columnspan=4, sticky="w", pady=(2, 0))
        o2 = ttk.Frame(opt)
        o2.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Checkbutton(o2, text="원본과 같은 폴더에 저장", variable=self.same_folder, command=self._toggle_out).pack(side="left")
        self.out_entry = ttk.Entry(o2, textvariable=self.outdir)
        self.out_entry.pack(side="left", fill="x", expand=True, padx=6)
        self.out_btn = ttk.Button(o2, text="저장 폴더...", command=self.pick_outdir)
        self.out_btn.pack(side="left")
        self._toggle_out()

        self.run_btn = ttk.Button(tab, text="PDF 변환 시작", command=self.start)
        self.run_btn.pack(anchor="e", padx=6, pady=(2, 6))

    def _build_inspect(self, tab):
        pad = dict(padx=6, pady=4)
        ttk.Label(tab, foreground="#444", justify="left", text=(
            "하네스 도면의 '부품 LIST'와 도면 본문(결선표 머리칸)을 도면번호별로 비교합니다.  CABLE은 제외.\n"
            "· CONNECTOR: 사양이 도면에 수량만큼 있어야 통과 (예: SMP-03V-NC 수량 5 → 결선표 5개)\n"
            "· TERMINAL 등: 사양만 비교 (도면에 있으면 통과)   · 도면에만 있고 부품 LIST에 없는 부품도 표시"
        )).pack(anchor="w", padx=8, pady=(6, 0))
        self.chk_files = FileList(tab, self, "검수할 하네스 도면 (DWG / DXF)")
        self.chk_files.tree.configure(height=3)
        self.chk_files.pack(fill="x", **pad)

        bar = ttk.Frame(tab)
        bar.pack(fill="x", **pad)
        self.check_btn = ttk.Button(bar, text="검수 시작", command=self.start_check)
        self.check_btn.pack(side="left")
        ttk.Label(bar, text="   보기:").pack(side="left")
        self.filter_btns = {}
        for f in FILTERS:
            b = ttk.Radiobutton(bar, text=f, value=f, variable=self.filter, command=self._fill_results)
            b.pack(side="left", padx=3)
            self.filter_btns[f] = b
        ttk.Button(bar, text="결과 저장 (CSV)...", command=self.save_csv).pack(side="right")

        res = ttk.Frame(tab)
        res.pack(fill="both", expand=True, **pad)
        cols = ("file", "no", "title", "result", "detail")
        self.res = ttk.Treeview(res, columns=cols, show="headings", height=10)
        for c, t, w in (("file", "파일", 170), ("no", "도면번호", 130), ("title", "제목", 200),
                        ("result", "결과", 90), ("detail", "내용", 300)):
            self.res.heading(c, text=t)
            self.res.column(c, width=w, stretch=c in ("title", "detail"))
        self.res.tag_configure("fail", foreground="#C00000")
        self.res.tag_configure("pass", foreground="#107010")
        self.res.tag_configure("none", foreground="#888888")
        sb = ttk.Scrollbar(res, orient="vertical", command=self.res.yview)
        self.res.configure(yscrollcommand=sb.set)
        self.res.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.res.bind("<<TreeviewSelect>>", self._show_detail)

        self.detail = tk.Text(tab, height=7, state="disabled", font=("맑은 고딕", 9))
        self.detail.pack(fill="x", padx=6, pady=(0, 4))

    def _toggle_out(self):
        st = "disabled" if self.same_folder.get() else "normal"
        self.out_entry.configure(state=st)
        self.out_btn.configure(state=st)

    # ------------------------------------------------------------------ convert tab
    def pick_outdir(self):
        d = filedialog.askdirectory(initialdir=self.outdir.get() or self.folder.get() or None)
        if d:
            self.outdir.set(d)

    def pick_template(self):
        f = filedialog.askopenfilename(
            title="도면틀 파일 선택", initialdir=self.folder.get() or None,
            filetypes=[("도면틀 (DWG/DXF/이미지/PDF)", "*.dwg *.dxf *.jpg *.jpeg *.png *.bmp *.pdf"), ("모든 파일", "*.*")])
        if f:
            self.template.set(f)

    def options(self) -> conv.Options:
        b = self.block.get().strip()
        b = "" if b == AUTO else b.split("  (")[0]
        return conv.Options(
            color_mode=COLOR_MODES[self.color.get()],
            paper=PAPER_MODES[self.paper.get()],
            frame_block=b,
            template=self.template.get().strip(),
            sort_by_number=self.sort_num.get(),
            save_mode=SAVE_MODES[self.save_mode.get()],
        )

    def scan_blocks(self):
        files = self.conv_files.selected()
        if not files:
            messagebox.showinfo(APP_NAME, "먼저 '도면 선택 (DWG)...'으로 도면을 목록에 넣어주세요.")
            return
        if self.busy():
            return
        self.write(f"[블록 목록] {files[0].name}")
        self._start_thread(self._scan_job, files[0], self.options())

    def _scan_job(self, f: Path, opts: conv.Options):
        blocks = conv.scan_blocks(f, opts, self.qlog)
        self.q.put(("blocks", [AUTO] + [f"{n}  ({c}개)" for n, c in blocks]))
        self.qlog(f"  블록 {len(blocks)}종 - '도면틀 블록'에서 선택할 수 있습니다.")

    def _check_opts(self, opts: conv.Options) -> bool:
        if opts.template and not Path(opts.template).exists():
            messagebox.showwarning(APP_NAME, "도면틀 파일을 찾을 수 없습니다.")
            return False
        return True

    def start(self):
        if self.busy():
            return
        files = self.conv_files.files()
        if not files:
            messagebox.showwarning(APP_NAME, "변환할 도면이 없습니다. '도면 선택 (DWG)...'으로 DWG/DXF 파일을 고르세요.")
            return
        if not self.same_folder.get() and not self.outdir.get():
            messagebox.showwarning(APP_NAME, "저장 폴더를 선택하세요.")
            return
        opts = self.options()
        if not self._check_opts(opts):
            return
        self._save_settings()
        self._start_thread(self._convert_job, files, opts)

    def _load_template(self, opts):
        if not opts.template:
            return None
        self.qlog(f"[도면틀] {Path(opts.template).name} 읽는 중...")
        return conv.load_template(opts.template, opts, self.qlog)

    def _convert_job(self, files: list[Path], opts: conv.Options):
        tmpl = self._load_template(opts)
        done: list[Path] = []
        for idx, f in enumerate(files, 1):
            if self.cancel_flag.is_set():
                break
            out_dir = f.parent if self.same_folder.get() else Path(self.outdir.get())
            out = out_dir / (f.stem + ".pdf")
            self.q.put(("cstatus", str(f), "변환 중..."))
            self.qlog(f"[{idx}/{len(files)}] {f.name}")
            try:
                n = conv.convert_file(
                    f, out, opts, self.qlog,
                    progress=lambda i, t, k=idx: self.q.put(("progress", (k - 1 + i / t) / len(files))),
                    cancelled=self.cancel_flag.is_set, template=tmpl)
                done.append(out if opts.save_mode != "split" else conv.split_dir(out))
                self.q.put(("cstatus", str(f), f"완료 ({n}쪽)"))
                if opts.save_mode != "split":
                    self.qlog(f"  → 저장: {out}")
            except conv.Cancelled:
                self.q.put(("cstatus", str(f), "취소"))
                self.qlog("  취소했습니다.")
                break
            except Exception as e:
                self.q.put(("cstatus", str(f), "실패"))
                self.qlog(f"  ✖ 오류: {e}")
                self.qlog(traceback.format_exc(limit=3))
            self.q.put(("progress", idx / len(files)))
        self.q.put(("done", f"{len(done)}/{len(files)}개 파일 변환 완료", done))

    # ------------------------------------------------------------------ inspect tab
    def start_check(self):
        if self.busy():
            return
        files = self.chk_files.files()
        if not files:
            messagebox.showwarning(APP_NAME, "검수할 도면이 없습니다. '도면 선택 (DWG)...'으로 하네스 도면을 고르세요.")
            return
        opts = self.options()
        if not self._check_opts(opts):
            return
        self._save_settings()
        self.sheets = []
        self._fill_results()
        self._start_thread(self._check_job, files, opts)

    def _check_job(self, files: list[Path], opts: conv.Options):
        tmpl = self._load_template(opts)
        for idx, f in enumerate(files, 1):
            if self.cancel_flag.is_set():
                break
            self.q.put(("kstatus", str(f), "검수 중..."))
            self.qlog(f"[검수 {idx}/{len(files)}] {f.name}")
            try:
                sheets = harness.inspect(f, opts, self.qlog, tmpl, self.cancel_flag.is_set)
                bad = sum(1 for s in sheets if s.bom and s.issues)
                good = sum(1 for s in sheets if s.ok)
                none = sum(1 for s in sheets if not s.bom)
                self.qlog(f"  통과 {good} · 불합격 {bad}" + (f" · 부품 LIST 없음 {none}" if none else ""))
                self.q.put(("sheets", f.name, sheets))
                self.q.put(("kstatus", str(f), f"통과 {good} / 불합격 {bad}"))
            except conv.Cancelled:
                self.q.put(("kstatus", str(f), "취소"))
                self.qlog("  취소했습니다.")
                break
            except Exception as e:
                self.q.put(("kstatus", str(f), "실패"))
                self.qlog(f"  ✖ 오류: {e}")
            self.q.put(("progress", idx / len(files)))
        self.q.put(("checked",))

    def _matches(self, s: harness.Sheet) -> bool:
        f = self.filter.get()
        return f == "전체" or s.status == f

    def _fill_results(self):
        self.res.delete(*self.res.get_children())
        counts = {f: 0 for f in FILTERS}
        for i, (fname, s) in enumerate(self.sheets):
            counts["전체"] += 1
            counts[s.status] = counts.get(s.status, 0) + 1
            if not self._matches(s):
                continue
            tag = "pass" if s.ok else ("fail" if s.bom else "none")
            detail = ("; ".join(s.issues) if s.issues else
                      f"{len([b for b in s.bom if b.kind not in harness.SKIP_KINDS])}개 항목 일치" if s.bom else
                      "부품 LIST를 찾지 못함")
            self.res.insert("", "end", iid=str(i), values=(fname, s.number, s.title, s.status, detail), tags=(tag,))
        for f, b in self.filter_btns.items():
            b.configure(text=f"{f} ({counts.get(f, 0)})")

    def _show_detail(self, _=None):
        sel = self.res.selection()
        if not sel:
            return
        fname, s = self.sheets[int(sel[0])]
        lines = [f"{s.number}  {s.title}   [{s.status}]   ({fname})"]
        if s.issues:
            lines += ["", "■ 확인 필요"] + [f"  ✖ {x}" for x in s.issues]
        if s.checked:
            lines += ["", "■ 일치"] + [f"  ✔ {x}" for x in s.checked]
        lines += ["", "■ 부품 LIST"] + [f"  {b.kind:<10} {b.spec:<28} {'' if b.qty is None else b.qty}" +
                                        ("   (비교 제외)" if b.kind in harness.SKIP_KINDS else "") for b in s.bom]
        lines += ["", "■ 도면 결선표 머리칸: " + (", ".join(s.headers) or "-")]
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("end", "\n".join(lines))
        self.detail.configure(state="disabled")

    def save_csv(self):
        if not self.sheets:
            messagebox.showinfo(APP_NAME, "저장할 검수 결과가 없습니다.")
            return
        f = filedialog.asksaveasfilename(title="검수 결과 저장", defaultextension=".csv",
                                         initialdir=self.folder.get() or None, initialfile="하네스_검수결과.csv",
                                         filetypes=[("CSV (Excel)", "*.csv")])
        if not f:
            return
        with open(f, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["파일", "도면번호", "제목", "결과", "확인 필요", "부품 LIST", "도면 결선표 머리칸"])
            for fname, s in self.sheets:
                w.writerow([fname, s.number, s.title, s.status, "\n".join(s.issues),
                            "\n".join(f"{b.kind} / {b.spec} / {'' if b.qty is None else b.qty}" for b in s.bom),
                            ", ".join(s.headers)])
        self.write(f"검수 결과 저장: {f}")

    # ------------------------------------------------------------------ threading
    def busy(self) -> bool:
        return bool(self.worker and self.worker.is_alive())

    def _start_thread(self, fn, *args):
        def wrap():
            try:
                fn(*args)
            except Exception as e:
                self.qlog(f"✖ 오류: {e}")
            finally:
                self.q.put(("idle",))
        self.cancel_flag.clear()
        self.run_btn.configure(state="disabled")
        self.check_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        self.pbar["value"] = 0
        self.worker = threading.Thread(target=wrap, daemon=True)
        self.worker.start()

    def qlog(self, msg: str):
        self.q.put(("log", msg))

    def write(self, msg: str):
        self.log.configure(state="normal")
        self.log.insert("end", msg + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _poll(self):
        try:
            while True:
                m = self.q.get_nowait()
                kind = m[0]
                if kind == "log":
                    self.write(m[1])
                elif kind == "cstatus":
                    self.conv_files.set_status(m[1], m[2])
                elif kind == "kstatus":
                    self.chk_files.set_status(m[1], m[2])
                elif kind == "progress":
                    self.pbar["value"] = m[1] * 100
                elif kind == "blocks":
                    self.block_cb.configure(values=m[1])
                elif kind == "sheets":
                    self.sheets += [(m[1], s) for s in m[2]]
                    self._fill_results()
                elif kind == "checked":
                    bad = sum(1 for _, s in self.sheets if s.bom and s.issues)
                    self.write(f"■ 검수 완료: {len(self.sheets)}장 중 불합격 {bad}장")
                    if bad:
                        self.filter.set("불합격")
                        self._fill_results()
                elif kind == "done":
                    self.write("■ " + m[1])
                    if self.open_after.get() and m[2]:
                        for p in m[2]:  # PDFs open in the default viewer, split output as a folder
                            try:
                                os.startfile(str(p))
                            except OSError as e:
                                self.write(f"  열기 실패: {p.name} ({e})")
                    else:
                        messagebox.showinfo(APP_NAME, m[1])
                elif kind == "idle":
                    st = "normal" if self.acads else "disabled"
                    self.run_btn.configure(state=st)
                    self.check_btn.configure(state=st)
                    self.cancel_btn.configure(state="disabled")
        except queue.Empty:
            pass
        self.after(100, self._poll)

    # ------------------------------------------------------------------ settings
    KEYS = ("folder", "outdir", "color", "paper", "template", "save_mode")

    def _load_settings(self):
        try:
            src = CFG_PATH if CFG_PATH.exists() else OLD_CFG
            d = json.loads(src.read_text(encoding="utf-8"))
        except Exception:
            return
        for k in self.KEYS:
            if k in d:
                getattr(self, k).set(d[k])
        for k, var in (("same_folder", self.same_folder), ("sort_by_number", self.sort_num),
                       ("open_after", self.open_after)):
            if k in d:
                var.set(d[k])

    def _save_settings(self):
        try:
            CFG_PATH.parent.mkdir(parents=True, exist_ok=True)
            d = {k: getattr(self, k).get() for k in self.KEYS}
            d.update(same_folder=self.same_folder.get(), sort_by_number=self.sort_num.get(),
                     open_after=self.open_after.get())
            CFG_PATH.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass


def cli(argv: list[str]) -> int:
    """AUTOPDF.exe --convert <drawing> [out.pdf] [--log file] [--split|--both]
       AUTOPDF.exe --check <drawing> [--log file]
    Same work as the GUI with default options, no window (automated tests)."""
    import sys
    args = argv[1:]

    def opt(name, default):
        if name in args:
            i = args.index(name)
            v = args[i + 1]
            del args[i:i + 2]
            return v
        return default

    logf = opt("--log", "")
    mode = "split" if "--split" in args else "both" if "--both" in args else "merged"
    check = "--check" in args
    files = [a for a in args if not a.startswith("--")]
    src = Path(files[0])
    fh = open(logf, "w", encoding="utf-8") if logf else None

    def log(m: str):
        if fh:
            fh.write(m + "\n")
            fh.flush()
        elif sys.stdout:
            print(m, flush=True)

    try:
        if check:
            for s in harness.inspect(src, conv.Options(), log):
                log(f"{s.number}\t{s.status}\t{' | '.join(s.issues)}")
            return 0
        out = Path(files[1]) if len(files) > 1 else src.with_suffix(".pdf")
        n = conv.convert_file(src, out, conv.Options(save_mode=mode), log)
        log(f"OK {n} pages -> {out}")
        return 0
    except Exception:
        log(traceback.format_exc())
        return 1
    finally:
        if fh:
            fh.close()


if __name__ == "__main__":
    import sys
    if "--convert" in sys.argv or "--check" in sys.argv:
        sys.exit(cli(sys.argv))
    App().mainloop()
