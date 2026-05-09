from __future__ import annotations

import os
import queue
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tkinter import BooleanVar, StringVar, Tk, Toplevel, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText

import tkinter as tk
from tkinter import ttk

from ai_writer import test_api_connection, generate_post
from blog_analyzer import analyze_style, fetch_rss_posts
from config import config
from excel_handler import ExcelHandler
from naver_poster import NaverPoster


@dataclass
class LogEvent:
    level: str
    message: str


class Logger:
    def __init__(self, root: Tk, text_widget: ScrolledText):
        self.root = root
        self.text = text_widget
        self.q: "queue.Queue[LogEvent]" = queue.Queue()
        self.logs_dir = Path(__file__).with_name("logs")
        self.logs_dir.mkdir(parents=True, exist_ok=True)

        self.text.configure(state="disabled")
        self._init_tags()
        self._poll()

    def _init_tags(self) -> None:
        self.text.tag_configure("INFO", foreground="#c8c4bb")
        self.text.tag_configure("SUCCESS", foreground="#a6e3a1")
        self.text.tag_configure("WARNING", foreground="#f9e2af")
        self.text.tag_configure("ERROR", foreground="#f38ba8")

    def log(self, message: str, level: str = "INFO") -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.q.put(LogEvent(level=level, message=f"[{ts}] {message}"))

    def clear(self) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")

    def save_to_file(self) -> Path:
        content = self.text.get("1.0", "end").strip()
        name = datetime.now().strftime("%Y-%m-%d_%H%M%S.txt")
        path = self.logs_dir / name
        path.write_text(content, encoding="utf-8")
        return path

    def _poll(self) -> None:
        try:
            while True:
                ev = self.q.get_nowait()
                self.text.configure(state="normal")
                self.text.insert("end", ev.message + "\n", ev.level)
                self.text.see("end")
                self.text.configure(state="disabled")
        except queue.Empty:
            pass
        self.root.after(80, self._poll)


class App:
    def __init__(self, root: Tk):
        self.root = root
        self.root.title("네이버 블로그 AI 자동화")
        self.root.geometry("820x680")
        self.root.configure(bg="#f4f2ee")

        self.running = False
        self.worker: threading.Thread | None = None

        self._set_style()
        self._build_layout()
        self._load_to_ui()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _set_style(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass

        default_font = _platform_font()
        self.root.option_add("*Font", default_font)

        style.configure("TFrame", background="#f4f2ee")
        style.configure("TLabel", background="#f4f2ee")
        style.configure("Header.TFrame", background="#1f2a37")
        style.configure("Header.TLabel", background="#1f2a37", foreground="white", font=(default_font[0], 12, "bold"))
        style.configure("Green.TButton", background="#2ea043", foreground="white")

    def _build_layout(self) -> None:
        # Header
        header = ttk.Frame(self.root, style="Header.TFrame")
        header.pack(fill="x", padx=0, pady=0)
        self.header_label = ttk.Label(header, text="네이버 블로그 AI 자동화", style="Header.TLabel")
        self.header_label.pack(side="left", padx=14, pady=10)
        self.ai_label = ttk.Label(header, text="", style="Header.TLabel")
        self.ai_label.pack(side="right", padx=14, pady=10)

        body = ttk.Frame(self.root)
        body.pack(fill="both", expand=True, padx=10, pady=10)

        # Sidebar (초안 목록은 MVP로 리스트만 구성)
        sidebar = ttk.Frame(body, width=200)
        sidebar.pack(side="left", fill="y", padx=(0, 10))
        ttk.Label(sidebar, text="임시저장 목록").pack(anchor="w", pady=(0, 6))
        self.draft_list = tk.Listbox(sidebar, height=20)
        self.draft_list.pack(fill="both", expand=True)
        self.draft_list.bind("<Double-Button-1>", self._preview_draft)

        # Main tabs
        main = ttk.Frame(body)
        main.pack(side="left", fill="both", expand=True)

        self.nb = ttk.Notebook(main)
        self.nb.pack(fill="both", expand=True)

        self.tab_settings = ttk.Frame(self.nb)
        self.tab_batch = ttk.Frame(self.nb)
        self.tab_logs = ttk.Frame(self.nb)
        self.nb.add(self.tab_settings, text="설정")
        self.nb.add(self.tab_batch, text="배치실행")
        self.nb.add(self.tab_logs, text="로그")

        self._build_tab_settings()
        self._build_tab_batch()
        self._build_tab_logs()

        # Statusbar
        status = ttk.Frame(self.root)
        status.pack(fill="x", padx=10, pady=(0, 10))
        self.status_var = StringVar(value="대기 중")
        ttk.Label(status, textvariable=self.status_var).pack(side="left")
        self.progress = ttk.Progressbar(status, mode="determinate")
        self.progress.pack(side="right", fill="x", expand=True, padx=(10, 0))

    def _build_tab_settings(self) -> None:
        frm = self.tab_settings

        # 1-1 스타일 분석
        style_box = ttk.LabelFrame(frm, text="블로그 스타일 분석")
        style_box.pack(fill="x", padx=8, pady=8)

        row1 = ttk.Frame(style_box)
        row1.pack(fill="x", padx=8, pady=6)
        ttk.Label(row1, text="블로그 ID").pack(side="left")
        self.blog_id_var = StringVar()
        ttk.Entry(row1, textvariable=self.blog_id_var, width=22).pack(side="left", padx=6)
        ttk.Button(row1, text="RSS 자동 분석", command=self._on_rss_analyze).pack(side="left")

        row2 = ttk.Frame(style_box)
        row2.pack(fill="x", padx=8, pady=(0, 6))
        ttk.Label(row2, text="직접 텍스트").pack(anchor="w")
        self.style_text = ScrolledText(row2, height=6)
        self.style_text.pack(fill="x", expand=True)
        ttk.Button(row2, text="스타일 분석하기", command=self._on_text_analyze).pack(anchor="e", pady=(6, 0))

        self.style_card = ttk.Label(style_box, text="(분석 결과가 여기에 표시됩니다)", wraplength=520, justify="left")
        self.style_card.pack(fill="x", padx=8, pady=(0, 8))

        # 1-2 AI 설정
        ai_box = ttk.LabelFrame(frm, text="AI API 설정")
        ai_box.pack(fill="x", padx=8, pady=8)

        self.ai_provider_var = StringVar(value="gemini")
        p_row = ttk.Frame(ai_box)
        p_row.pack(fill="x", padx=8, pady=6)
        ttk.Label(p_row, text="제공사").pack(side="left")
        for label, val in [("Gemini", "gemini"), ("Claude", "claude"), ("OpenAI", "openai")]:
            ttk.Radiobutton(p_row, text=label, value=val, variable=self.ai_provider_var).pack(side="left", padx=6)

        key_row = ttk.Frame(ai_box)
        key_row.pack(fill="x", padx=8, pady=6)
        ttk.Label(key_row, text="API 키").pack(side="left")
        self.api_key_var = StringVar()
        self.api_key_entry = ttk.Entry(key_row, textvariable=self.api_key_var, show="*", width=42)
        self.api_key_entry.pack(side="left", padx=6)
        self.api_test_label = ttk.Label(key_row, text="(미테스트)")
        self.api_test_label.pack(side="left", padx=6)
        ttk.Button(key_row, text="연결 테스트", command=self._on_test_api).pack(side="right")

        cp_row = ttk.Frame(ai_box)
        cp_row.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Label(cp_row, text="커스텀 프롬프트").pack(anchor="w")
        self.custom_prompt = ScrolledText(cp_row, height=3)
        self.custom_prompt.insert("1.0", "추가 지시사항 (예: 말투를 더 친근하게, 이모지 많이 사용 등)")
        self.custom_prompt.pack(fill="x", expand=True)

        # 1-3 네이버 설정
        nv_box = ttk.LabelFrame(frm, text="네이버 계정 설정")
        nv_box.pack(fill="x", padx=8, pady=8)

        n1 = ttk.Frame(nv_box)
        n1.pack(fill="x", padx=8, pady=6)
        ttk.Label(n1, text="아이디").pack(side="left")
        self.naver_id_var = StringVar()
        ttk.Entry(n1, textvariable=self.naver_id_var, width=22).pack(side="left", padx=6)
        ttk.Label(n1, text="비밀번호").pack(side="left", padx=(12, 0))
        self.naver_pw_var = StringVar()
        self.naver_pw_entry = ttk.Entry(n1, textvariable=self.naver_pw_var, show="*", width=22)
        self.naver_pw_entry.pack(side="left", padx=6)
        self.show_pw = BooleanVar(value=False)
        ttk.Checkbutton(n1, text="표시", variable=self.show_pw, command=self._toggle_pw).pack(side="left")

        n2 = ttk.Frame(nv_box)
        n2.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Label(n2, text="발행 유형").pack(side="left")
        self.publish_var = StringVar(value="temp")
        self.publish_combo = ttk.Combobox(n2, textvariable=self.publish_var, values=["temp", "now"], width=10, state="readonly")
        self.publish_combo.pack(side="left", padx=6)
        ttk.Label(n2, text="포스팅 간격(초)").pack(side="left", padx=(12, 0))
        self.delay_var = StringVar(value="30")
        ttk.Spinbox(n2, from_=5, to=300, textvariable=self.delay_var, width=8).pack(side="left", padx=6)
        ttk.Label(n2, text="타이핑 속도").pack(side="left", padx=(12, 0))
        self.type_delay_var = StringVar(value="0.03")
        ttk.Spinbox(n2, from_=0.01, to=0.1, increment=0.01, textvariable=self.type_delay_var, width=8).pack(
            side="left", padx=6
        )

        # 1-4 버튼
        btn_row = ttk.Frame(frm)
        btn_row.pack(fill="x", padx=8, pady=8)
        ttk.Button(btn_row, text="설정 저장", command=self._on_save).pack(side="left")
        ttk.Button(btn_row, text="설정 불러오기", command=self._on_load).pack(side="left", padx=8)

    def _build_tab_batch(self) -> None:
        frm = self.tab_batch

        file_box = ttk.LabelFrame(frm, text="파일")
        file_box.pack(fill="x", padx=8, pady=8)
        r = ttk.Frame(file_box)
        r.pack(fill="x", padx=8, pady=6)
        self.excel_path_var = StringVar()
        ttk.Entry(r, textvariable=self.excel_path_var, width=52).pack(side="left", padx=(0, 6))
        ttk.Button(r, text="파일 선택", command=self._on_pick_excel).pack(side="left")
        ttk.Button(r, text="샘플 파일 생성", command=self._on_create_sample).pack(side="left", padx=6)

        table_box = ttk.LabelFrame(frm, text="키워드 미리보기")
        table_box.pack(fill="both", expand=True, padx=8, pady=8)

        cols = ("no", "title", "hint", "status")
        self.tree = ttk.Treeview(table_box, columns=cols, show="headings", height=10)
        self.tree.heading("no", text="번호")
        self.tree.heading("title", text="제목")
        self.tree.heading("hint", text="참고내용")
        self.tree.heading("status", text="상태")
        self.tree.column("no", width=50, anchor="center")
        self.tree.column("title", width=220)
        self.tree.column("hint", width=240)
        self.tree.column("status", width=100, anchor="center")
        self.tree.pack(fill="both", expand=True, padx=8, pady=8)

        opt = ttk.Frame(frm)
        opt.pack(fill="x", padx=8, pady=(0, 8))
        self.generate_only_var = BooleanVar(value=False)
        self.headless_var = BooleanVar(value=False)
        ttk.Checkbutton(opt, text="AI 글 생성만 (포스팅 X)", variable=self.generate_only_var).pack(side="left")
        ttk.Checkbutton(opt, text="브라우저 숨기기 (headless 모드)", variable=self.headless_var).pack(side="left", padx=10)

        run_row = ttk.Frame(frm)
        run_row.pack(fill="x", padx=8, pady=8)
        self.start_btn = ttk.Button(run_row, text="▶ 전체 자동화 시작", command=self._on_start, style="Green.TButton")
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(run_row, text="■ 중지", command=self._on_stop, state="disabled")
        self.stop_btn.pack(side="left", padx=8)
        self.current_item_var = StringVar(value="")
        ttk.Label(run_row, textvariable=self.current_item_var).pack(side="left", padx=10)

    def _build_tab_logs(self) -> None:
        frm = self.tab_logs
        tools = ttk.Frame(frm)
        tools.pack(fill="x", padx=8, pady=8)

        self.log_text = ScrolledText(frm, height=18, bg="#0f0f0d", fg="#c8c4bb", insertbackground="#c8c4bb")
        self.log_text.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.logger = Logger(self.root, self.log_text)

        ttk.Button(tools, text="로그 지우기", command=self.logger.clear).pack(side="left")
        ttk.Button(tools, text="로그 저장", command=self._on_save_log).pack(side="left", padx=8)

    def _load_to_ui(self) -> None:
        self.ai_provider_var.set(config.data.get("ai_provider", "gemini"))
        self.naver_id_var.set(config.data.get("naver_id", ""))
        self.naver_pw_var.set(config.data.get("naver_pw", ""))
        self.publish_var.set(config.data.get("publish_type", "temp"))
        self.delay_var.set(str(config.data.get("post_delay_sec", 30)))
        self.type_delay_var.set(str(config.data.get("type_delay_sec", 0.03)))
        self.excel_path_var.set(config.data.get("excel_path", ""))
        self.custom_prompt.delete("1.0", "end")
        self.custom_prompt.insert("1.0", config.data.get("custom_prompt", ""))
        self.ai_label.configure(text=f"AI: {self.ai_provider_var.get()}")

        self._refresh_tree()
        self._refresh_drafts()

    def _sync_from_ui(self) -> None:
        provider = self.ai_provider_var.get().strip()
        config.data["ai_provider"] = provider
        config.data["naver_id"] = self.naver_id_var.get().strip()
        config.data["naver_pw"] = self.naver_pw_var.get().strip()
        config.data["publish_type"] = self.publish_var.get().strip()
        config.data["post_delay_sec"] = int(float(self.delay_var.get() or "30"))
        config.data["type_delay_sec"] = float(self.type_delay_var.get() or "0.03")
        config.data["excel_path"] = self.excel_path_var.get().strip()
        config.data["custom_prompt"] = (self.custom_prompt.get("1.0", "end") or "").strip()

        # API 키는 provider에 맞는 필드에 넣어두되, .env 저장 안내는 사용자에게 맡김
        key = self.api_key_var.get().strip()
        if key:
            if provider == "gemini":
                config.data["gemini_api_key"] = key
            elif provider == "claude":
                config.data["claude_api_key"] = key
            elif provider == "openai":
                config.data["openai_api_key"] = key

    def _toggle_pw(self) -> None:
        self.naver_pw_entry.configure(show="" if self.show_pw.get() else "*")

    def _on_save(self) -> None:
        self._sync_from_ui()
        try:
            config.save()
            self.logger.log("설정 저장 완료", level="SUCCESS")
        except Exception as e:
            self.logger.log(f"설정 저장 실패: {e}", level="ERROR")

    def _on_load(self) -> None:
        config.load()
        self._load_to_ui()
        self.logger.log("설정 불러오기 완료", level="SUCCESS")

    def _on_test_api(self) -> None:
        self._sync_from_ui()
        ok, msg = test_api_connection(self.ai_provider_var.get())
        self.api_test_label.configure(text=("✅" if ok else "❌") + " " + msg)
        self.logger.log(msg, level="SUCCESS" if ok else "ERROR")

    def _on_rss_analyze(self) -> None:
        blog_id = self.blog_id_var.get().strip()
        if not blog_id:
            messagebox.showwarning("입력 필요", "블로그 ID를 입력하세요.")
            return
        self._sync_from_ui()
        self.logger.log(f"RSS 분석 시작: {blog_id}")
        try:
            posts = fetch_rss_posts(blog_id)
            self.logger.log(f"RSS 글 {len(posts)}개 가져옴", level="SUCCESS")
            style = analyze_style(blog_id=blog_id, provider=self.ai_provider_var.get())
            config.data["blog_style"] = style
            self._render_style(style)
            self.logger.log("스타일 분석 완료", level="SUCCESS")
        except Exception as e:
            self.logger.log(f"RSS/스타일 분석 실패: {e}", level="ERROR")
            messagebox.showerror("실패", str(e))

    def _on_text_analyze(self) -> None:
        txt = (self.style_text.get("1.0", "end") or "").strip()
        if not txt:
            messagebox.showwarning("입력 필요", "분석할 텍스트를 붙여넣으세요.")
            return
        self._sync_from_ui()
        self.logger.log("텍스트 스타일 분석 시작")
        style = analyze_style(text=txt, provider=self.ai_provider_var.get())
        config.data["blog_style"] = style
        self._render_style(style)
        self.logger.log("스타일 분석 완료", level="SUCCESS")

    def _render_style(self, style: dict) -> None:
        s = (
            f"어조: {style.get('tone','')}\n"
            f"문체: {style.get('style','')}\n"
            f"단락: {style.get('paragraph','')}\n"
            f"이모지: {style.get('emoji','')}\n"
            f"어휘: {style.get('vocabulary','')}\n"
            f"시작: {style.get('greeting','')}\n"
            f"마무리: {style.get('closing','')}\n"
        ).strip()
        self.style_card.configure(text=s)

    def _on_pick_excel(self) -> None:
        path = filedialog.askopenfilename(filetypes=[("Excel files", "*.xlsx")])
        if not path:
            return
        self.excel_path_var.set(path)
        self._sync_from_ui()
        self._refresh_tree()

    def _on_create_sample(self) -> None:
        path = filedialog.asksaveasfilename(defaultextension=".xlsx", filetypes=[("Excel files", "*.xlsx")])
        if not path:
            return
        try:
            ExcelHandler.create_sample(path)
            self.logger.log(f"샘플 파일 생성: {path}", level="SUCCESS")
            self.excel_path_var.set(path)
            self._sync_from_ui()
            self._refresh_tree()
        except Exception as e:
            self.logger.log(f"샘플 생성 실패: {e}", level="ERROR")

    def _refresh_tree(self) -> None:
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        path = (self.excel_path_var.get() or "").strip()
        if not path or not Path(path).exists():
            return
        try:
            eh = ExcelHandler(path)
            rows = eh.load_rows()
            for i, r in enumerate(rows, start=1):
                self.tree.insert("", "end", values=(i, r["title"], r.get("hint", ""), r.get("status", "")))
        except Exception as e:
            self.logger.log(f"엑셀 로드 실패: {e}", level="ERROR")

    def _refresh_drafts(self) -> None:
        self.draft_list.delete(0, "end")
        out_dir = Path(__file__).with_name(config.data.get("output_dir", "output"))
        out_dir.mkdir(parents=True, exist_ok=True)
        for p in sorted(out_dir.glob("*.txt"))[-50:]:
            self.draft_list.insert("end", p.name)

    def _preview_draft(self, _event=None) -> None:
        sel = self.draft_list.curselection()
        if not sel:
            return
        name = self.draft_list.get(sel[0])
        path = Path(__file__).with_name(config.data.get("output_dir", "output")) / name
        if not path.exists():
            return
        win = Toplevel(self.root)
        win.title(f"미리보기 - {name}")
        txt = ScrolledText(win, height=26, width=90)
        txt.pack(fill="both", expand=True)
        txt.insert("1.0", path.read_text(encoding="utf-8", errors="ignore"))

    def _on_save_log(self) -> None:
        try:
            p = self.logger.save_to_file()
            self.logger.log(f"로그 저장: {p}", level="SUCCESS")
        except Exception as e:
            self.logger.log(f"로그 저장 실패: {e}", level="ERROR")

    def _on_start(self) -> None:
        if self.running:
            return
        self._sync_from_ui()
        missing = config.validate()
        if missing:
            messagebox.showwarning("설정 누락", f"필수 설정 누락: {', '.join(missing)}")
            return
        if not self.excel_path_var.get().strip():
            messagebox.showwarning("입력 필요", "엑셀 파일을 선택하세요.")
            return

        if not messagebox.askyesno("확인", "전체 자동화를 시작할까요?"):
            return

        self.running = True
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.progress.configure(value=0, maximum=100)
        self.status_var.set("실행 중")

        self.worker = threading.Thread(target=self.run_automation, daemon=True)
        self.worker.start()

    def _on_stop(self) -> None:
        self.running = False
        self.logger.log("중지 요청됨(현재 작업 완료 후 중지)", level="WARNING")

    def run_automation(self) -> None:
        try:
            excel_path = self.excel_path_var.get().strip()
            eh = ExcelHandler(excel_path)
            rows = eh.get_pending_rows()
            if not rows:
                self.logger.log("처리할 항목 없음", level="WARNING")
                return

            generate_only = self.generate_only_var.get()
            headless = self.headless_var.get()

            with NaverPoster(
                config.data["naver_id"],
                config.data["naver_pw"],
                publish_type=config.data.get("publish_type", "temp"),
                type_delay=float(config.data.get("type_delay_sec", 0.03)),
                headless=headless,
            ) as poster:
                if not generate_only:
                    poster.login()

                self.progress.configure(maximum=len(rows), value=0)

                out_dir = Path(__file__).with_name(config.data.get("output_dir", "output"))
                out_dir.mkdir(parents=True, exist_ok=True)

                for i, row in enumerate(rows):
                    if not self.running:
                        break

                    title = row["title"]
                    hint = row.get("hint", "")
                    self.current_item_var.set(f"{i+1}/{len(rows)}: {title}")
                    self.logger.log(f"[{i+1}/{len(rows)}] AI 글 생성 중: {title}")

                    content = generate_post(title=title, hint=hint, style_info=config.data.get("blog_style", {}))
                    eh.mark_generated(row["row"], content)

                    # 텍스트 파일로도 저장(초안 목록용)
                    fname = datetime.now().strftime("%Y-%m-%d_%H%M%S") + f"_{_safe_filename(title)}.txt"
                    (out_dir / fname).write_text(content, encoding="utf-8")
                    self._refresh_drafts()

                    if not generate_only:
                        self.logger.log("  네이버 포스팅 중...")
                        ok = poster.post_one(title=title, content=content)
                        if ok:
                            eh.mark_done(row["row"])
                            self.logger.log("  ✅ 완료", level="SUCCESS")
                        else:
                            eh.mark_error(row["row"], "포스팅 실패")
                            self.logger.log("  ❌ 포스팅 실패", level="ERROR")

                    self.progress.configure(value=i + 1)

                    if i < len(rows) - 1:
                        delay = int(config.data.get("post_delay_sec", 30))
                        self.logger.log(f"  ⏳ {delay}초 대기 중...")
                        for _ in range(delay):
                            if not self.running:
                                break
                            time.sleep(1)

            self.logger.log("🎉 전체 완료!", level="SUCCESS")
        except Exception as e:
            self.logger.log(f"❌ 치명적 오류: {e}", level="ERROR")
            import traceback

            self.logger.log(traceback.format_exc(), level="ERROR")
        finally:
            self.running = False
            self.root.after(0, lambda: self.start_btn.configure(state="normal"))
            self.root.after(0, lambda: self.stop_btn.configure(state="disabled"))
            self.root.after(0, lambda: self.status_var.set("대기 중"))

    def _on_close(self) -> None:
        if self.running:
            if not messagebox.askyesno("확인", "실행 중입니다. 종료할까요?"):
                return
            self.running = False
        self.root.destroy()


def _safe_filename(s: str) -> str:
    return "".join(c for c in s if c.isalnum() or c in (" ", "_", "-")).strip().replace(" ", "_")[:40]


def _platform_font():
    import sys

    if sys.platform == "win32":
        return ("맑은 고딕", 10)
    if sys.platform == "darwin":
        return ("AppleGothic", 10)
    return ("Noto Sans CJK KR", 10)


def main() -> None:
    root = Tk()
    app = App(root)
    root.mainloop()


if __name__ == "__main__":
    # ttk가 mac에서 깨지는 경우 대비
    os.environ.setdefault("TK_SILENCE_DEPRECATION", "1")
    main()

