import React, { useState, useEffect } from "react";
import { useThreads } from "../hooks/useThreads";
import { semanticSearch, getUISnapshot, API_BASE } from "../lib/api";
import { ThreadCard } from "../components/ThreadCard";
import { SemanticThread } from "../lib/types";
import { motion, AnimatePresence } from "framer-motion";
import { Search, FileText, AlertTriangle, FolderArchive, X } from "lucide-react";

export function ExplorePage() {
  const { threads, loading } = useThreads();
  const [query, setQuery] = useState("");
  const [searchResults, setSearchResults] = useState<SemanticThread[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [filter, setFilter] = useState<"all" | "active" | "recent" | "archived">("all");
  const [searchAvailable, setSearchAvailable] = useState(true);
  const [fileResults, setFileResults] = useState<any[] | null>(null);
  const [selectedThread, setSelectedThread] = useState<SemanticThread | null>(null);

  useEffect(() => {
    getUISnapshot().then(snap => {
      if (snap && snap.explore && snap.explore.search_available === false) {
        setSearchAvailable(false);
      }
    });
  }, []);

  const handleSearch = async () => {
    if (!query.trim()) { setSearchResults(null); setFileResults(null); return; }
    setSearching(true);
    try {
      const [t_results, f_results] = await Promise.all([
        semanticSearch(query),
        fetch(`${API_BASE}/api/rpc`, {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ op: "files_search", payload: { query, k: 20, mode: "hybrid" } })
        }).then(r => r.json()).catch(() => null)
      ]);
      setSearchResults(t_results);
      if (f_results?.ok && f_results.data) {
        setFileResults(f_results.data.rows || f_results.data.results || []);
      } else {
        setFileResults([]);
      }
    } catch {
      setSearchResults([]);
      setFileResults([]);
    }
    setSearching(false);
  };

  const filteredThreads = (searchResults || threads).filter(t =>
    filter === "all" ? true : t.status === filter
  );

  // Search hints — prefer hints derived from the user's real threads; fall back
  // to a small set of *example* natural-language queries so the user understands
  // that Explore is a semantic search, not a filename grep.
  // (These are example placeholders, not mock data — they appear only when the
  // user has no threads yet to derive hints from.)
  const exampleSemanticQueries = [
    "continue routing work",
    "where I left off yesterday",
    "files I changed this week",
  ];
  const dynamicHints = threads
    .filter(t => t.name && t.name !== "No active thread yet")
    .slice(0, 3)
    .map(t => t.name.toLowerCase());
  const searchHints = dynamicHints.length > 0 ? dynamicHints : exampleSemanticQueries;

  return (
    <div id="explore-page" style={{ height: "100%", display: "flex", flexDirection: "column" }}>
      {/* Search bar */}
      <div style={{ padding: "20px 24px 16px" }}>
        <div style={{
          display: "flex", alignItems: "center", gap: 10, padding: "10px 16px",
          background: "var(--color-bg-input)", border: "1px solid var(--color-border-subtle)",
          borderRadius: "var(--radius-xl)",
        }}>
          <Search size={16} color="var(--color-text-muted)" />
          <input id="semantic-search" value={query}
            onChange={e => setQuery(e.target.value)}
            onKeyDown={e => e.key === "Enter" && handleSearch()}
            placeholder="Search threads, work, concepts..."
            style={{ flex: 1, fontSize: "var(--text-md)", color: "var(--color-text-primary)" }}
          />
          {query && (
            <button onClick={() => { setQuery(""); setSearchResults(null); setFileResults(null); }}
              style={{ display: "flex", alignItems: "center", justifyContent: "center", padding: "4px", borderRadius: "50%", background: "rgba(255,255,255,0.05)" }}><X size={14} color="var(--color-text-muted)" /></button>
          )}
        </div>
        {/* Dynamic search hints from real threads */}
        {!query && searchHints.length > 0 && (
          <div style={{ display: "flex", gap: 8, marginTop: 10, flexWrap: "wrap" }}>
            {searchHints.map((hint, i) => (
              <button key={i} onClick={() => setQuery(hint)} style={{
                padding: "4px 10px", fontSize: "var(--text-xs)", color: "var(--color-text-muted)",
                background: "var(--color-bg-card)", border: "1px solid var(--color-border-card)",
                borderRadius: "var(--radius-pill)", transition: "all var(--transition-fast)",
              }}>{hint}</button>
            ))}
          </div>
        )}
      </div>

      {/* Filters */}
      <div style={{ display: "flex", gap: 4, padding: "0 24px 16px" }}>
        {(["all", "active", "recent", "archived"] as const).map(f => (
          <button key={f} onClick={() => setFilter(f)} style={{
            padding: "6px 14px", fontSize: "var(--text-xs)",
            fontWeight: filter === f ? 600 : 400,
            color: filter === f ? "var(--color-accent-primary)" : "var(--color-text-muted)",
            background: filter === f ? "var(--color-accent-subtle)" : "transparent",
            borderRadius: "var(--radius-pill)",
            border: `1px solid ${filter === f ? "rgba(139,124,246,0.15)" : "transparent"}`,
          }}>{f.charAt(0).toUpperCase() + f.slice(1)}</button>
        ))}
      </div>

      {/* Thread grid */}
      <div style={{ flex: 1, overflowY: "auto", padding: "0 24px 24px" }}>
        {loading || searching ? (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))", gap: 12 }}>
            {[1, 2, 3].map(i => <div key={i} className="skeleton" style={{ height: 120 }} />)}
          </div>
        ) : !searchAvailable ? (
          <div className="empty-state">
            <div className="empty-state-icon"><AlertTriangle size={32} color="var(--color-status-warning)" style={{ opacity: 0.8 }} /></div>
            <div className="empty-state-title">Semantic filesystem is not mounted</div>
            <div className="empty-state-text">Thread search and filesystem indexing is currently offline.</div>
            <div style={{ display: "flex", gap: 8, marginTop: 16 }}>
              <button onClick={() => fetch(`${API_BASE}/api/rpc`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ op: "remount_fs" }) }).then(() => window.dispatchEvent(new CustomEvent("notify", { detail: { kind: "success", title: "Remount Initiated", body: "Filesystem remount triggered." } })))} style={{ padding: "6px 16px", borderRadius: "var(--radius-pill)", background: "rgba(255,255,255,0.05)", border: "1px solid var(--color-border-subtle)", color: "var(--color-text-primary)", fontSize: "var(--text-xs)", cursor: "pointer" }}>Remount</button>
              <button onClick={() => window.dispatchEvent(new CustomEvent("notify", { detail: { kind: "info", title: "Diagnostics", body: "Please visit the Control Plane dashboard for system health." } }))} style={{ padding: "6px 16px", borderRadius: "var(--radius-pill)", background: "rgba(255,255,255,0.05)", border: "1px solid var(--color-border-subtle)", color: "var(--color-text-primary)", fontSize: "var(--text-xs)", cursor: "pointer" }}>Diagnostics</button>
            </div>
          </div>
        ) : filteredThreads.length === 0 ? (
          <div className="empty-state">
            <div className="empty-state-icon"><FolderArchive size={32} color="var(--color-text-muted)" style={{ opacity: 0.4 }} /></div>
            <div className="empty-state-title">
              {searchResults !== null ? "No threads found" : "No semantic threads yet"}
            </div>
            <div className="empty-state-text">
              {searchResults !== null
                ? "No threads found for this query — try a different search term."
                : "Open or edit files and Anion will group your work automatically."
              }
            </div>
          </div>
        ) : (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))", gap: 12 }}>
            {filteredThreads.map((thread, i) => (
              <div key={thread.id} className="animate-slide-up" style={{ animationDelay: `${i * 50}ms` }}>
                <ThreadCard thread={thread} onSelect={setSelectedThread} />
              </div>
            ))}
          </div>
        )}

        {/* Semantic File Results */}
        {fileResults !== null && fileResults.length > 0 && (
          <div className="animate-slide-up" style={{ marginTop: 32, animationDelay: "200ms" }}>
            <div style={{ marginBottom: 16, fontSize: "var(--text-sm)", color: "var(--color-text-muted)", fontWeight: 600, display: "flex", alignItems: "center", gap: 8 }}>
              <FileText size={16} color="var(--color-accent-primary)" /> Semantic File Matches
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {fileResults.map((f, i) => (
                <div key={i} className="card" style={{ padding: "12px 16px", cursor: "pointer", transition: "all 0.2s" }} onClick={() => {
                  fetch(`${API_BASE}/api/companion/pin`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path: f.path }) })
                    .then(() => window.dispatchEvent(new CustomEvent("notify", { detail: { kind: "success", title: "File Pinned", body: `Pinned ${f.path} to context.` } })));
                }}>
                  <div style={{ fontSize: "var(--text-sm)", color: "var(--color-accent-primary)", fontWeight: 500, wordBreak: "break-all" }}>
                    {f.path || f.name || "Unknown File"}
                  </div>
                  {(f.snippet || f.text || f.content) && (
                    <div style={{ 
                      fontSize: "var(--text-xs)", color: "var(--color-text-secondary)", marginTop: 6, 
                      maxHeight: 40, overflow: "hidden", textOverflow: "ellipsis", display: "-webkit-box", 
                      WebkitLineClamp: 2, WebkitBoxOrient: "vertical", lineHeight: "1.4"
                    }}>
                      {f.snippet || f.text || f.content}
                    </div>
                  )}
                  {f.score !== undefined && (
                    <div style={{ fontSize: 10, color: "var(--color-text-muted)", marginTop: 8, opacity: 0.6 }}>
                      Relevance: {(f.score * 100).toFixed(1)}%
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Thread Details Modal */}
      <AnimatePresence>
        {selectedThread && (
          <div style={{ position: "fixed", inset: 0, background: "rgba(0,0,0,0.6)", zIndex: 100, display: "flex", alignItems: "center", justifyContent: "center", backdropFilter: "blur(4px)" }} onClick={() => setSelectedThread(null)}>
            <motion.div
              initial={{ opacity: 0, scale: 0.95, y: 10 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              exit={{ opacity: 0, scale: 0.95, y: 10 }}
              transition={{ type: "spring", damping: 25, stiffness: 400 }}
              onClick={e => e.stopPropagation()}
              className="card"
              style={{ width: 550, maxWidth: "90%", maxHeight: "85vh", overflowY: "auto", padding: 24, background: "var(--color-bg-base)", border: "1px solid var(--color-border-card)", boxShadow: "0 24px 50px rgba(0,0,0,0.5)" }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 16 }}>
                <div>
                  <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6 }}>
                    <span className="status-dot" style={{ background: selectedThread.status === "active" ? "var(--color-status-healthy)" : "var(--color-text-muted)" }} />
                    <span style={{ fontSize: "var(--text-xs)", textTransform: "uppercase", letterSpacing: 1, color: "var(--color-text-muted)", fontWeight: 600 }}>{selectedThread.status}</span>
                  </div>
                  <h2 style={{ fontSize: 20, fontWeight: 600, color: "var(--color-text-primary)", margin: 0 }}>{selectedThread.name}</h2>
                </div>
                <button onClick={() => setSelectedThread(null)} style={{ background: "rgba(255,255,255,0.05)", border: "1px solid var(--color-border-subtle)", borderRadius: "var(--radius-pill)", width: 28, height: 28, display: "flex", alignItems: "center", justifyContent: "center", color: "var(--color-text-muted)", cursor: "pointer", transition: "all 0.2s" }} onMouseOver={e => (e.currentTarget.style.color = "var(--color-text-primary)")} onMouseOut={e => (e.currentTarget.style.color = "var(--color-text-muted)")}><X size={14} /></button>
              </div>
              
              <p style={{ fontSize: "var(--text-sm)", color: "var(--color-text-secondary)", lineHeight: 1.6, marginBottom: 24 }}>
                {selectedThread.summary}
              </p>

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16, marginBottom: 24, padding: "12px 16px", background: "var(--color-bg-card)", borderRadius: "var(--radius-md)", border: "1px solid var(--color-border-subtle)" }}>
                <div>
                  <div style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)", marginBottom: 4 }}>Workspace</div>
                  <div style={{ fontSize: "var(--text-sm)", color: "var(--color-text-primary)", fontWeight: 500 }}>{selectedThread.workspace || "Global Context"}</div>
                </div>
                <div>
                  <div style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)", marginBottom: 4 }}>Last Active</div>
                  <div style={{ fontSize: "var(--text-sm)", color: "var(--color-text-primary)", fontWeight: 500 }}>
                    {selectedThread.last_active_relative || (selectedThread.last_active ? new Date(typeof selectedThread.last_active === 'number' && selectedThread.last_active < 10000000000 ? selectedThread.last_active * 1000 : selectedThread.last_active).toLocaleString() : "Unknown")}
                  </div>
                </div>
              </div>

              {selectedThread.key_files && selectedThread.key_files.length > 0 && (
                <div style={{ marginBottom: 24 }}>
                  <div style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)", marginBottom: 10, fontWeight: 600, textTransform: "uppercase", letterSpacing: 0.5 }}>Key Files Involved</div>
                  <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                    {selectedThread.key_files.map((f, i) => (
                      <div key={i} style={{ fontSize: "var(--text-xs)", color: "var(--color-accent-primary)", padding: "6px 10px", background: "rgba(139,124,246,0.08)", borderRadius: 6, fontFamily: "var(--font-mono)", border: "1px solid rgba(139,124,246,0.1)" }}>
                        {f}
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {selectedThread.recent_changes && selectedThread.recent_changes.length > 0 && (
                <div style={{ marginBottom: 20 }}>
                  <div style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)", marginBottom: 10, fontWeight: 600, textTransform: "uppercase", letterSpacing: 0.5 }}>Recent Activity Timeline</div>
                  <div style={{ display: "flex", flexDirection: "column", gap: 10, borderLeft: "2px solid rgba(255,255,255,0.05)", marginLeft: 6, paddingLeft: 12 }}>
                    {selectedThread.recent_changes.map((c, i) => (
                      <div key={i} style={{ fontSize: "var(--text-xs)", color: "var(--color-text-secondary)", display: "flex", flexDirection: "column", position: "relative" }}>
                        <span style={{ position: "absolute", left: -19, top: 4, width: 8, height: 8, borderRadius: "50%", background: "var(--color-accent-primary)", border: "2px solid var(--color-bg-base)" }} />
                        <span style={{ lineHeight: 1.5 }}>{c}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

            </motion.div>
          </div>
        )}
      </AnimatePresence>
    </div>
  );
}
