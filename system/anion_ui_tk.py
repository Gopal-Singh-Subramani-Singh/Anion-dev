#!/usr/bin/env python3
"""
Anion OS – Tkinter UI (no extra deps)
- Shows Events, Summaries, Nudges (with actions), and Search
- Talks to your existing EventLogger in anion_ct.py
- Non-blocking: long calls run in threads; UI updates via .after()
"""
import os, sys, json, threading, queue, time, traceback, re
import tkinter as tk
import os, sys, json, threading, queue, time, traceback
import tkinter as tk
from tkinter import ttk, messagebox
OLLAMA_EMBED_ENDPOINT = "http://127.0.0.1:11434/api/embeddings"
DEFAULT_SUMM_MODEL = "qwen2.5-coder:3b" # Or keep "llama3.2:3b"
DEFAULT_EMBED_MODEL = "nomic-embed-text" 
import os
import sys
import site

# Define the script's directory first
try:
    script_dir = os.path.dirname(os.path.abspath(__file__))
except NameError:
    script_dir = os.path.abspath('.')

# 1. Add the script's own directory to the path (fixes anion_ct import)
if script_dir not in sys.path:
    sys.path.append(script_dir)

# 2. Check if we need to activate the venv
if sys.prefix == sys.base_prefix:
    # We are NOT in a venv. We need to find and activate it.
    venv_dir = os.path.join(script_dir, '.venv')
    
    # Build the path to site-packages
    py_version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    site_packages = os.path.join(venv_dir, 'lib', py_version, 'site-packages')

    if os.path.isdir(site_packages):
        # Add the venv's site-packages to the path
        site.addsitedir(site_packages)
        print(f"Auto-activating venv: {venv_dir}")
    else:
        print(f"WARNING: Could not find venv site-packages at: {site_packages}")
# --- Import your backend ---
try:
    import anion_ct as backend
except Exception as e:
    print("Failed to import anion_ct.py:", e, file=sys.stderr)
    raise

DB_DEFAULT = os.path.expanduser("~/.anion/context/events.db")

# ---------- Small helpers ----------

def run_bg(fn, on_done=None, on_error=None):
    """Run fn() in a thread. Deliver result to on_done(res) in main thread."""
    q = queue.Queue()

    def _runner():
        try:
            r = fn()
            q.put(("ok", r))
        except Exception as ex:
            q.put(("err", ex, traceback.format_exc()))

    threading.Thread(target=_runner, daemon=True).start()

    def _check():
        try:
            status, *rest = q.get_nowait()
        except queue.Empty:
            root.after(60, _check)
            return
        if status == "ok":
            if on_done: on_done(rest[0])
        else:
            if on_error: on_error(rest[0], rest[1])

    root.after(60, _check)

def human_ts(ts):
    return ts.replace("T", " ").split("+")[0] if isinstance(ts, str) else str(ts)

def _run_ollama_pull(model_name: str):
    """Run 'ollama pull' in a non-blocking thread."""
    def _puller():
        if not shutil.which("ollama"):
            print(f"Cannot auto-pull: 'ollama' command not found.")
            return
        try:
            print(f"[UI] Auto-pulling model: ollama pull {model_name}")
            # Run the command. We don't care about the output, just that it runs.
            subprocess.run(
                ["ollama", "pull", model_name],
                timeout=300, check=True, # 5-minute timeout
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            print(f"[UI] Auto-pull complete: {model_name}")
        except Exception as e:
            print(f"[UI] Auto-pull failed for {model_name}: {e}")
            
    # Run this in a daemon thread so it doesn't block the app
    threading.Thread(target=_puller, daemon=True).start()

# ---------- App ----------

class AnionUI(ttk.Frame):
    def __init__(self, master, db_path=DB_DEFAULT):
        super().__init__(master)
        self.db_path = db_path
        self.logger = backend.EventLogger(db_path=self.db_path, jsonl_path=None, enable_metrics=False)
        self.pack(fill="both", expand=True)
        self._build_ui()
        self._refresh_all()
        # in AnionUI.__init__ after creating EventLogger
        print("UI DB:", self.logger.db_path)
        self.status.set(f"DB: {self.logger.db_path}")

    def show_formatted_popup(self, title: str, content: any):
        """Displays a custom, scrollable popup window with smart formatting."""
        popup = tk.Toplevel(self.master)
        popup.title(title)
        
        # Make modal
        popup.transient(self.master)
        popup.grab_set()
        
        # --- Content ---
        txt_frame = ttk.Frame(popup)
        txt = tk.Text(txt_frame, wrap="word", height=20, width=70, relief="flat", font=("TkDefaultFont", 10))
        vsb = ttk.Scrollbar(txt_frame, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=vsb.set)
        
        txt.pack(side="left", fill="both", expand=True, padx=(5,0), pady=5)
        vsb.pack(side="right", fill="y", padx=(0,5), pady=5)
        txt_frame.pack(fill="both", expand=True)

        # --- Smart Content Formatting ---
        content_str = ""
        if title == "Run Action Result" and isinstance(content, dict):
            # Special, human-readable formatting for Action results
            content_str += f"Action ID: {content.get('id')}\n"
            content_str += f"Command:   {content.get('command')}\n"
            content_str += f"CWD:       {content.get('cwd')}\n\n"
            
            if content.get('dry_run') == True:
                content_str += "Status: Dry Run (command not executed)."
            elif 'exit_code' in content:
                content_str += f"Status: Executed\n"
                content_str += f"Exit Code: {content.get('exit_code')}\n\n"
                
                stdout = (content.get('stdout') or "").strip()
                stderr = (content.get('stderr') or "").strip()
                
                if stdout:
                    content_str += "--- Output (stdout) ---\n"
                    content_str += stdout + "\n"
                if stderr:
                    content_str += "\n--- Error (stderr) ---\n"
                    content_str += stderr + "\n"
            else:
                # Fallback for an unknown dictionary format
                content_str = json.dumps(content, indent=2)
                
        elif isinstance(content, dict) or isinstance(content, list):
            # Fallback for any other dictionaries
            content_str = json.dumps(content, indent=2)
        else:
            # This handles Summary, which is just a string
            content_str = str(content)
        # --- End Formatting ---
            
        txt.insert("1.0", content_str)
        
        # --- NEW: Special Formatting for Recent Context ---
        if title == "Recent Context":
            txt.configure(state="normal") # Unlock to apply tags
            txt.delete("1.0", "end") # Clear the raw text
            
            # Define tags for colors
            txt.tag_configure("ts", foreground="#888888")
            txt.tag_configure("ai", foreground="#0088ff", font=("TkDefaultFont", 10, "bold"))
            txt.tag_configure("terminal", foreground="#00bb00")
            txt.tag_configure("system", foreground="#ff8800", font=("TkDefaultFont", 10, "bold"))
            txt.tag_configure("app", foreground="#cc00cc")
            txt.tag_configure("meta", foreground="#aaaaaa", font=("TkDefaultFont", 9, "italic"))

            for line in str(content).splitlines():
                if not line.strip():
                    continue
                
                # Parse the log line: [timestamp] source: event (metadata)
                ts_match = re.match(r"^(\[.*?\])\s+(\w+):(.*)", line)
                if not ts_match:
                    txt.insert("end", line + "\n")
                    continue
                
                ts, source, rest = ts_match.groups()
                
                txt.insert("end", f"{ts} ", "ts")
                txt.insert("end", f"{source: <9}", source) # Apply tag based on source
                
                # Event and Metadata
                meta_parts = rest.split("(", 1)
                if len(meta_parts) == 2 and meta_parts[1].endswith(")"):
                    event = meta_parts[0].strip()
                    meta = "(" + meta_parts[1].strip()
                    txt.insert("end", f" {event}\n")
                    txt.insert("end", f"    {meta}\n", "meta")
                else:
                    txt.insert("end", f" {rest.strip()}\n")
            
        # --- END NEW LOGIC ---

        txt.configure(state="disabled") # Make read-only

        # --- Close Button ---
        btn_frame = ttk.Frame(popup, padding=5)
        btn_close = ttk.Button(btn_frame, text="Close", command=popup.destroy)
        btn_close.pack()
        btn_frame.pack(fill="x")

        # Center the popup (same as before)
        popup.update_idletasks()
        master_x = self.master.winfo_x()
        master_y = self.master.winfo_y()
        master_w = self.master.winfo_width()
        master_h = self.master.winfo_height()
        popup_w = popup.winfo_width()
        popup_h = popup.winfo_height()
        x = master_x + (master_w - popup_w) // 2
        y = master_y + (master_h - popup_h) // 2
        popup.geometry(f"+{x}+{y}")
        
        btn_close.focus_set()
        popup.wait_window()
    # ---- UI layout ----
    def _build_ui(self):
        # Window layout weights
        self.master.columnconfigure(0, weight=1)
        self.master.rowconfigure(0,  weight=1)

        # ── Top toolbar ──────────────────────────────────────────────────────────────
        bar = ttk.Frame(self)
        bar.pack(side="top", fill="x", padx=8, pady=6)

        # Search entry
        self.search_var = tk.StringVar()
        ttk.Entry(bar, textvariable=self.search_var, width=50).pack(side="left", padx=(0,6))

        # Search buttons (keep both modes handy)
        self.btn_search_kw = ttk.Button(bar, text="Search (keyword)", command=self.on_search_keyword)
        self.btn_search_kw.pack(side="left")

        self.btn_search_hybrid = ttk.Button(bar, text="Search (hybrid)", command=self.on_search_hybrid)
        self.btn_search_hybrid.pack(side="left", padx=(6,0))

        # Utility buttons
        self.btn_refresh = ttk.Button(bar, text="Refresh", command=self._refresh_all)
        self.btn_refresh.pack(side="left", padx=(6,0))

        self.btn_rules = ttk.Button(bar, text="Run Rules Now", command=self.on_rules_run)
        self.btn_rules.pack(side="left", padx=(6,0))

        self.btn_summary = ttk.Button(bar, text="Generate Summary", command=self.on_generate_summary)
        self.btn_summary.pack(side="left", padx=(12,0))

        self.btn_context = ttk.Button(bar, text="Preview Context", command=self.on_preview_context)
        self.btn_context.pack(side="left", padx=(6,0))
        self.btn_clear_cd = ttk.Button(bar, text="Clear Cooldowns", command=self.on_clear_cooldowns)
        self.btn_clear_cd.pack(side="left", padx=(6,0))
        # Model pickers
        ttk.Label(bar, text="LLM:").pack(side="left", padx=(12,2))
        self.summ_model_var = tk.StringVar(value=DEFAULT_SUMM_MODEL)
        self.summ_model_box = ttk.Combobox(
            bar, textvariable=self.summ_model_var, width=16, state="readonly",
            # Add "gemma2" (or your specific model name) here:
            values=["llama3.2:3b", "qwen2.5-coder:3b","phi4-mini:latest"]
        )
        self.summ_model_box.pack(side="left")

        ttk.Label(bar, text="Embed:").pack(side="left", padx=(8,2))
        self.embed_model_var = tk.StringVar(value=DEFAULT_EMBED_MODEL)
        self.embed_model_box = ttk.Combobox(
            bar, textvariable=self.embed_model_var, width=18, state="readonly",
            values=[DEFAULT_EMBED_MODEL, "st:all-MiniLM-L6-v2"]
        )
        self.embed_model_box.pack(side="left")

        # ── Notebook tabs ────────────────────────────────────────────────────────────
        nb = ttk.Notebook(self)
        nb.pack(side="top", fill="both", expand=True, padx=8, pady=(0,8))

        # Events tab
        self.events_tree = self._make_tree(nb, ("Time", "Source", "Event", "Meta"))
        nb.add(self.events_tree.master, text="Events")
        self.results_list = self._make_tree(nb, ("Time", "Source", "Event", "Score"))
        nb.add(self.results_list.master, text="Search Results")

        # Summaries tab (simple text view; refreshed after summary generation)
        self.summ_text = tk.Text(nb, wrap="word", height=10)
        self.summ_text.configure(font=("TkDefaultFont", 10))
        nb.add(self.summ_text, text="Summaries")

# Nudges & Actions tab
        # Use a PanedWindow to create a resizable split
        paned_window = ttk.PanedWindow(nb, orient=tk.VERTICAL)
        nb.add(paned_window, text="Nudges & Actions")

        # --- Top Pane: Nudges ---
        # We create the tree, which lives inside its own frame (tree.master)
        self.nudges_tree = self._make_tree(paned_window, ("Time", "Key", "Message"))
        # We add the tree's MASTER FRAME to the paned window
        paned_window.add(self.nudges_tree.master, weight=1)

        # --- Bottom Pane: Actions ---
        # Create a simple frame to hold the controls AND the actions tree
        actions_frame = ttk.Frame(paned_window)
        paned_window.add(actions_frame, weight=1)

        # Actions controls (at the top of the bottom frame)
        act_bar = ttk.Frame(actions_frame)
        act_bar.pack(side="top", fill="x", padx=4, pady=4)

        self.btn_actions_list = ttk.Button(act_bar, text="List Actions", command=self.on_actions_list)
        self.btn_actions_list.pack(side="left")

        self.btn_action_run = ttk.Button(act_bar, text="Run Action", command=self.on_action_run)
        self.btn_action_run.pack(side="left", padx=(6,0))

        self.action_id_var = tk.StringVar()
        ttk.Entry(act_bar, textvariable=self.action_id_var, width=8).pack(side="left", padx=(6,4))

        self.dry_run_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(act_bar, text="Dry run", variable=self.dry_run_var).pack(side="left")

        self.yes_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(act_bar, text="Force --yes", variable=self.yes_var).pack(side="left")

        # Actions list (below the controls, in the bottom frame)
        self.actions_tree = self._make_tree(actions_frame, ("ID", "Status", "Label", "Command"))
        # We pack the tree's MASTER FRAME into the bottom frame
        self.actions_tree.master.pack(side="top", fill="both", expand=True, padx=4, pady=(0,6))

        # ── Status bar ───────────────────────────────────────────────────────────────
        self.status = tk.StringVar(value="Ready")
        statusbar = ttk.Label(self.master, textvariable=self.status,
                              anchor="w", relief="sunken")
        statusbar.pack(side="bottom", fill="x")

        # ── First refresh ───────────────────────────────────────────────────────────
        self._tick()


    def on_generate_summary(self):
        model = (self.summ_model_var.get() or DEFAULT_SUMM_MODEL).strip()
        last_n = 50
        self.status.set(f"Summarizing last {last_n} events with {model}…")
        self._busy(True)

        def fn():
            # your backend wrapper -> string
            return (self.logger.run_summarizer(last_n=last_n, model=model, store=True) or "").strip()

        def done(text, err):
            self._busy(False)
            if err:
                messagebox.showerror("Summary error", str(err))
                self.status.set("Summary failed")
                return
            if not text:
                text = "(no summary)"
            self.show_formatted_popup("Generated Summary", text) # <-- CHANGED
            # refresh summaries tab (if present)
            if hasattr(self, "_refresh_summaries_tab"):
                self._refresh_summaries_tab()
            # keep focus on Summaries tab
            try:
                self.nb.select(self.summ_text)
            except Exception:
                pass
            self.status.set("Summary generated")

        self._run_bg(fn, done)


    def on_preview_context(self):
        self.status.set("Building recent context…")
        self._busy(True)
        def fn():
            return self.logger.build_context_snippet(n=30)
        def done(text, err):
            self._busy(False)
            if err:
                messagebox.showerror("Context error", str(err))
                self.status.set("Context failed")
                return
            self.show_formatted_popup("Recent Context", text or "(empty)") # <-- CHANGED
            self.status.set("Context ready")
        self._run_bg(fn, done)

    def _render_results(self, rows):
        # Ensure the Search Results tab exists
        if not hasattr(self, "results_list") or self.results_list is None:
            # lazily create the tab if it wasn't built
            self.results_list = self._make_tree(self.nb, ("Time", "Source", "Event", "Score"))
            self.nb.add(self.results_list.master, text="Search Results")

        tree = self.results_list
        for iid in tree.get_children():
            tree.delete(iid)

        for r in (rows or []):
            # tolerate sqlite3.Row or dict
            if not isinstance(r, dict):
                try: r = dict(r)
                except Exception: r = {}
            ts  = r.get("timestamp", "") or r.get("ts", "")
            src = r.get("source", "")    or r.get("kind", "")
            ev  = (r.get("event", "") or r.get("data", "") or "")
            ev  = str(ev).replace("\n", " ")[:160]
            sc  = r.get("score", r.get("embed", r.get("kw", "")))
            try: sc = f"{float(sc):.3f}"
            except Exception: sc = str(sc) if sc is not None else ""

            tree.insert("", "end", values=[ts, src, ev, sc])

        # switch to results tab
        try:
            self.nb.select(self.results_list.master)
        except Exception:
            pass

    def _refresh_summaries_tab(self):
        """Render latest summaries into the Text widget."""
        try:
            rows = self.logger.fetch_summaries(limit=50)
        except Exception as e:
            self.summ_text.delete("1.0", "end")
            self.summ_text.insert("end", f"(error loading summaries: {e})")
            return

        self.summ_text.delete("1.0", "end")
        if not rows:
            self.summ_text.insert("end", "(no summaries yet)")
            return

        for r in rows:
            # tolerate sqlite3.Row or dict
            if not isinstance(r, dict):
                try:
                    r = dict(r)
                except Exception:
                    r = {}
            ts  = r.get("created_at", "") or r.get("ts", "")
            txt = r.get("summary", "") or ""
            self.summ_text.insert("end", f"[{ts}] {txt}\n\n")


    def on_search_keyword(self):
        q = self.search_var.get().strip()
        if not q:
            return
        self.status.set(f"Searching (keyword): {q}")
        self._busy(True)
        def fn():
            return self.logger.search_keyword(q, k=10)  # your existing keyword path
        def done(results, err):
            self._busy(False)
            if err:
                messagebox.showerror("Search error", str(err)); self.status.set("Search failed"); return
            self._render_results(results)
            self.status.set(f"Found {len(results)}")
        self._run_bg(fn, done)

    def on_search_hybrid(self):
        q = self.search_var.get().strip()
        if not q:
            return
        embed_model = (self.embed_model_var.get() or DEFAULT_EMBED_MODEL).strip()
        self.status.set(f"Searching (hybrid) with {embed_model}: {q}")
        self._busy(True)
        def fn():
            return self.logger.search_hybrid(q, k=10, pool=300, embed_model=embed_model)
        def done(results, err):
            self._busy(False)
            if err:
                messagebox.showerror("Search error", str(err)); self.status.set("Search failed"); return
            # If embeddings unavailable, your backend should still return keyword hits; show a small note:
            if results and all(float(r.get("embed", 0.0)) == 0.0 for r in results):
                messagebox.showwarning("Embeddings unavailable",
                                       "Only keyword scores shown. Check your embed model or provider.")
            self._render_results(results)
            self.status.set(f"Found {len(results)}")
        self._run_bg(fn, done)



    def on_clear_cooldowns(self):
        """Clear nudges & attached actions (cooldowns) to re-trigger rules immediately."""
        if not tk.messagebox.askyesno("Clear Cooldowns",
                                      "This will delete all stored nudges and pending actions.\nContinue?"):
            return
        self.status.set("Clearing cooldowns…")

        def work():
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("DELETE FROM nudge_actions")
                cur.execute("DELETE FROM nudges")
                self.logger._conn.commit()
            return True

        def done(_):
            self._refresh_nudges()
            self._list_actions()
            self.status.set("Cooldowns cleared")

        self._run_bg(work, lambda res, err: done(res) if not err else None)




    def _make_tree(self, parent, headings):
        frame = ttk.Frame(parent)
        tree = ttk.Treeview(frame, columns=headings, show="headings", height=10)
        for h in headings:
            tree.heading(h, text=h)
            tree.column(h, stretch=True, anchor="w", width=120)
        vsb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="left", fill="y")
        return tree

    # ---- Actions ----

    def _tick(self):
        # light auto-refresh (only events/nudges) every 10s
        self._refresh_events()
        self._refresh_nudges()
        self.after(10_000, self._tick)



    def _busy(self, on: bool):
        """Enable/disable toolbar buttons while work is running."""
        state = "disabled" if on else "normal"
        for name in (
            "btn_search_kw", "btn_search_hybrid", "btn_refresh", "btn_rules",
            "btn_summary", "btn_context", "btn_clear_cd", "btn_actions_list", "btn_action_run"
        ):
            btn = getattr(self, name, None)
            if btn is not None:
                try:
                    btn.config(state=state)
                except Exception:
                    pass

    def _run_bg(self, fn, done_cb):
        """
        Adapter that uses the module-level run_bg() but gives your handler a uniform
        callback: done_cb(result, error). Also routes errors to _on_error.
        """
        def _ok(res):
            # ensure UI-thread
            self.master.after(0, lambda: done_cb(res, None))
        def _err(ex, tb):
            # show error + notify handler
            self.master.after(0, lambda: done_cb(None, ex))
            try:
                self._on_error(ex, tb)
            except Exception:
                pass
        # module-level run_bg provided at top of file
        run_bg(fn, on_done=_ok, on_error=_err)



    def _refresh_all(self):
        self._refresh_events()
        self._refresh_summaries()
        self._refresh_nudges()
        self._list_actions()
        self.status.set("Refreshed")

    def _refresh_events(self):
        def work():
            # Pull last 200 events
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("SELECT id, timestamp, source, event, metadata FROM events ORDER BY id DESC LIMIT 200")
                return [dict(r) for r in cur.fetchall()]
        def done(rows):
            t = self.events_tree
            t.delete(*t.get_children())
            for r in rows:
                meta = r.get("metadata")
                if isinstance(meta, (bytes, bytearray)): meta = meta.decode("utf-8", "ignore")
                if isinstance(meta, dict): meta = json.dumps(meta)
                t.insert("", "end", values=(human_ts(r["timestamp"]), r["source"], r["event"], (meta or "")[:120]))
        self._run_bg(work, lambda res, err: done(res) if not err else None)

    def _refresh_summaries(self):
        def work():
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("SELECT created_at, summary FROM summaries ORDER BY id DESC LIMIT 8")
                return [dict(r) for r in cur.fetchall()]
        def done(rows):
            self.summ_text.delete("1.0", "end")
            for r in rows[::-1]:
                self.summ_text.insert("end", f"[{human_ts(r['created_at'])}]\n{r['summary'].strip()}\n\n")
            self.summ_text.see("end")
        self._run_bg(work, lambda res, err: done(res) if not err else None)


    def _refresh_nudges(self):
        def work():
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("SELECT id, key, message, created_at FROM nudges ORDER BY id DESC LIMIT 100")
                return [dict(r) for r in cur.fetchall()]
        def done(rows):
            t = self.nudges_tree
            t.delete(*t.get_children())
            for r in rows:
                t.insert("", "end", values=(human_ts(r["created_at"]), r["key"], r["message"]))
        self._run_bg(work, lambda res, err: done(res) if not err else None)


    def _list_actions(self):
        def work():
            return self.logger.list_pending_actions(limit=200)
        def done(rows):
            t = self.actions_tree
            t.delete(*t.get_children())
            for r in rows:
                status = "pending" if not r["executed_at"] else f"done (exit {r.get('exit_code')})"
                t.insert("", "end", values=(r["id"], status, r["label"], r["command"]))
        self._run_bg(work, lambda res, err: done(res) if not err else None)


    def on_actions_list(self):
        self._list_actions()
        self.status.set("Actions listed")

    def on_action_run(self):
        try:
            action_id = int(self.action_id_var.get().strip())
        except Exception:
            messagebox.showerror("Run Action", "Enter a valid numeric Action ID (select from list).")
            return

        dry = self.dry_run_var.get()
        yes = self.yes_var.get()
        self.status.set(f"Running action #{action_id} (dry_run={dry}, yes={yes})...")

        def work():
            return self.logger.run_action(action_id, dry_run=dry, assume_yes=yes)
        def done(res):
            self._list_actions()
            self.show_formatted_popup("Run Action Result", res) # <-- CHANGED
            self.status.set(f"Action #{action_id} complete")
        self._run_bg(work, lambda res, err: done(res) if not err else None)

    def on_rules_run(self):
        self.status.set("Running rules…")
        def work():
            # ensure latest rules.yaml picked up
            try:
                self.logger._refresh_rule_cfg_if_changed()
            except Exception:
                pass
            return self.logger.run_rules_once()
        def done(n):
            self._refresh_nudges()
            self._list_actions()
            self.status.set(f"Rules emitted {n} nudge(s)")
        self._run_bg(work, lambda res, err: done(res) if not err else None)

    def _probe_ollama_embeddings(self, model_name: str) -> bool:
        # only probe when we’re intending to use Ollama (not sentence-transformers)
        if model_name.startswith("st:"):
            return True
        import urllib.request, json
        req = urllib.request.Request(OLLAMA_EMBED_ENDPOINT, method="POST",
                                     headers={"Content-Type": "application/json"},
                                     data=json.dumps({"model": model_name, "prompt": "ping"}).encode("utf-8"))
        try:
            with urllib.request.urlopen(req, timeout=3) as resp:
                return resp.status == 200
        except Exception:
            return False
    def on_search(self):
        q = (self.search_var.get() or "").strip()
        if not q:
            messagebox.showinfo("Search", "Type a query first.")
            return
        embed_model = self.embed_model_var.get().strip() or DEFAULT_EMBED_MODEL
        self.status.set(f"Searching: {q!r} (embed={embed_model})")

        def work():
            # probe embeddings availability (Ollama only)
            if not self._probe_ollama_embeddings(embed_model):
                # fallback to keyword search to avoid empty results
                hits = self.logger.search_keyword(q, k=20) if hasattr(self.logger, "search_keyword") \
                       else self.logger.search_hybrid(q, k=1, pool=1, embed_model=embed_model)  # safe fallback
                return ("fallback", hits)

            hits = self.logger.search_hybrid(q, k=12, pool=400, embed_model=embed_model)
            return ("hybrid", hits)

        def done(res):
            mode, rows = res
            if mode == "fallback":
                messagebox.showwarning("Embeddings unavailable",
                    "Ollama embeddings endpoint isn’t responding for this model.\n"
                    "Showing keyword results instead.\n\nTip: choose an embed model that supports embeddings or use st:<name>.")
                if not embed_model.startswith("st:"):
                    print(f"Triggering background pull for {embed_model}")
                    _run_ollama_pull(embed_model)
            # render rows (same as before)
            t = self.events_tree
            t.delete(*t.get_children())
            for h in rows:
                ts = h.get("timestamp") or h.get("ts")
                ev = h.get("event")
                kw = h.get("kw"); emb = h.get("embed"); sc = h.get("score")
                detail = ev
                if sc is not None:
                    detail = f"{ev}  (score={round(float(sc),3)}, kw={round(float(kw or 0),3)}, emb={round(float(emb or 0),3)})"
                t.insert("", "end", values=(human_ts(ts), h.get("source"), detail, ""))
            self.status.set(f"Search ({mode}) done: {len(rows)} results")

        self._run_bg(work, lambda res, err: done(res) if not err else None)


    def _on_error(self, ex, tb):
        self.status.set(f"Error: {ex}")
        print(tb, file=sys.stderr)
        messagebox.showerror("Error", f"{ex}\n\n{tb}")

# ---------- main ----------

if __name__ == "__main__":
    root = tk.Tk()
    root.title("Anion OS — Context Engine")
    # nicer default sizing
    root.geometry("1100x720")
    style = ttk.Style()
    if "clam" in style.theme_names(): style.theme_use("clam")
    app = AnionUI(root, db_path=DB_DEFAULT)
    root.mainloop()

