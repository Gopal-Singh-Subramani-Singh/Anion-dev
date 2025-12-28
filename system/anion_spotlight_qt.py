#!/usr/bin/env python3
"""
ANION Spotlight — Textual TUI (Client)
- Connects to the central anion_ct.py database (events.db)
- Searches the file_vecs table using the EventLogger's search methods.
"""
import os, sys, threading, time
from typing import Optional # <-- ADD THIS LINE
# --- Central Backend Import ---
try:
    import anion_ct
except ImportError:
    print("FATAL: Cannot import anion_ct.py. Make sure it is in the same directory.")
    sys.exit(1)

# --- Textual UI Imports ---
from textual.app import App, ComposeResult
from textual.widgets import Input, Static, DataTable, Footer
from textual.containers import Horizontal

# --- Helpers ---
def _open_file_externally(p: str):
    """Cross-platform file open."""
    if sys.platform.startswith("linux"):
        os.system(f'xdg-open "{p}" &')
    elif sys.platform == "darwin":
        os.system(f'open "{p}" &')
    else:
        try:
            os.startfile(p)
        except Exception:
            pass # os.startfile not on all platforms

def _reveal_in_folder(p: str):
    """Cross-platform reveal in folder."""
    folder = os.path.dirname(p) or "."
    if sys.platform.startswith("linux"): os.system(f'xdg-open "{folder}" &')
    elif sys.platform == "darwin": os.system(f'open "{folder}" &')
    else:
        try:
            os.startfile(folder)
        except Exception:
            pass

class SpotlightTUI(App):
    CSS = """
    Screen { layout: vertical; }
    #bar { dock: top; height: 3; }
    #results { width: 70%; }
    #preview { 
        width: 30%; 
        padding: 1 1; 
        border-left: solid white 20%;
    }
    DataTable { height: 100%; }
    """
    BINDINGS = [
        ("escape", "quit", "Quit"),
        ("enter", "open_file", "Open"),
        ("r", "reveal_file", "Reveal"),
        ("c", "copy_path", "Copy Path"),
        ("s", "summarize", "Summarize (AI)"),
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # --- Initialize the connection to the backend ---
        self.logger = anion_ct.EventLogger()
        self.search_debounce_timer = None

    def compose(self) -> ComposeResult:
        self.query = Input(placeholder="Search files (hybrid)...", id="bar")
        self.table = DataTable(id="results")
        self.table.add_columns("Path", "Score", "Modified")
        self.preview = Static("", id="preview")
        yield self.query
        with Horizontal():
            yield self.table
            yield self.preview
        yield Footer()

    def on_mount(self):
        self.query.focus()

    def on_input_changed(self, ev: Input.Changed):
        # Debounce the search to avoid too many calls
        if self.search_debounce_timer:
            self.search_debounce_timer.stop() # <-- FIX
        self.search_debounce_timer = self.set_timer(
            0.18, lambda: self._search_now(ev.value)
        )

    def on_data_table_row_selected(self):
        # Update preview when a row is clicked
        self._update_preview()

    def _update_preview(self):
        row = self.table.cursor_row
        if row is None: return
        try:
            # Get the preview text stored in the row's metadata (see _search_now)
            preview_text = self.table.rows[row].meta.get("preview", "")
            self.preview.update(preview_text or "(no preview)")
        except Exception:
            self.preview.update("")

    def _search_now(self, q: str):
        q = (q or "").strip()
        self.table.clear()
        self.preview.update("")
        if not q:
            return

        # --- Run search in a thread to keep UI fast ---
        def work():
            try:
                # Call the new hybrid file search from the Context Engine
                hits = self.logger.search_files_hybrid(q, k=50)
            except Exception as e:
                hits = []
                self.call_from_thread(self.preview.update, f"Search Error:\n{e}")

            # --- Update UI from the main thread ---
            def ui_update():
                self.table.clear()
                if not hits:
                    self.table.add_row("(no results)", "", "")
                    self.preview.update("")
                    return
                
                # Store preview text and path in the row's metadata
                for h in hits:
                    ts = time.strftime('%Y-%m-%d %H:%M', time.localtime(h.get('mtime', 0)))
                    self.table.add_row(
                        h["path"], 
                        f"{h['score']:.3f}", 
                        ts,
                        meta={"preview": h.get("preview", ""), "path": h["path"]}
                    )
                
                # Show preview for the first result
                if self.table.row_count > 0:
                    self.table.cursor_row = 0
                    self._update_preview()

            self.call_from_thread(ui_update)
        
        threading.Thread(target=work, daemon=True).start()

    def _get_current_path(self) -> Optional[str]:
        """Gets the path from the currently selected table row."""
        if self.table.row_count == 0: return None
        row_key = self.table.cursor_row
        if row_key is None: return None
        try:
            return self.table.rows[row_key].meta.get("path")
        except Exception:
            return None

    def action_open_file(self):
        p = self._get_current_path()
        if p: _open_file_externally(p)

    def action_reveal_file(self):
        p = self._get_current_path()
        if p: _reveal_in_folder(p)

    def action_copy_path(self):
        p = self._get_current_path()
        if p and os.system('command -v xclip >/dev/null 2>&1') == 0:
            os.system(f'printf %s "{p}" | xclip -selection clipboard')

    def action_summarize(self):
        p = self._get_current_path()
        preview = self.preview.renderable
        if not p or not preview:
            self.preview.update("Select a file to summarize.")
            return

        self.preview.update("[Summarizing with AI...]")
        
        # --- Run summary in a thread ---
        def work():
            try:
                # Use the Context Engine's summarizer
                prompt = (
                    "Summarize the following file excerpt for a quick preview. "
                    f"The file path is {p}. Do not repeat the path in your summary.\n\n"
                    f"Excerpt:\n{preview}"
                )
                # We use the 'ask' method as a generic text generator
                summary = self.logger.ask(prompt, k=0) # k=0 skips event search
            except Exception as e:
                summary = f"(Summary Error: {e})"
            
            self.call_from_thread(self.preview.update, summary)
        
        threading.Thread(target=work, daemon=True).start()


if __name__ == "__main__":
    SpotlightTUI().run()