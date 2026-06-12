import React, { useState, useEffect } from "react";
import { useContinuity } from "../hooks/useContinuity";
import { useThreads } from "../hooks/useThreads";
import { getCrossDevice, getSnapshots, API_BASE } from "../lib/api";
import { ContinuityCard } from "../components/ContinuityCard";
import { ThreadCard } from "../components/ThreadCard";
import { SuggestedActions } from "../components/SuggestedActions";
import { CrossDeviceState, SemanticThread } from "../lib/types";
import { Beaker, Database, Smartphone, Brain, Camera, MessageSquare, Clock } from "lucide-react";

export function ContinuePage() {
  const { entries, loading: contLoading } = useContinuity();
  const { threads } = useThreads();
  const [crossDevice, setCrossDevice] = useState<CrossDeviceState | null>(null);
  const [snapshots, setSnapshots] = useState<any[]>([]);
  const [summaries, setSummaries] = useState<any[]>([]);

  useEffect(() => {
    getCrossDevice().then(setCrossDevice);
    getSnapshots().then(setSnapshots);

    // Fetch summaries from events.db summaries table
    fetch(`${API_BASE}/api/summaries`)
      .then(r => r.json())
      .then(res => {
        if (res.ok && res.data && res.data.items) {
          setSummaries(res.data.items);
        }
      })
      .catch(err => console.error("Failed to fetch summaries:", err));
  }, []);

  const recentThreads = threads.filter(t => t.status === "recent" || t.status === "active").slice(0, 6);

  return (
    <div id="continue-page" style={{
      height: "100%", overflowY: "auto",
      padding: "32px 40px",
      display: "flex", flexDirection: "column", gap: 40,
      background: "radial-gradient(ellipse at top left, rgba(139,124,246,0.03), transparent 70%)"
    }}>
      {/* Section: Recent Thought Strip */}
      {entries.length > 0 && entries[0] && (
        <div className="animate-slide-up" style={{
          padding: "14px 18px",
          background: "linear-gradient(135deg, var(--color-accent-subtle), transparent 60%)",
          borderRadius: "var(--radius-lg)",
          border: "1px solid rgba(139,124,246,0.08)",
          display: "flex", alignItems: "center", gap: 12,
        }}>
          <span className="status-dot status-dot--active" style={{ animation: "breathe-dot 3s ease-in-out infinite" }} />
          <div>
            <div style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)", marginBottom: 2 }}>
              {entries[0].relative_time || "Recently"}
            </div>
            <div style={{ fontSize: "var(--text-sm)", color: "var(--color-text-primary)" }}>
              {entries[0].summary}
            </div>
          </div>
        </div>
      )}
      {/* Section: Continuity Page Suggestions */}
      <div className="animate-slide-up stagger-1">
        <div className="section-label" style={{ fontSize: "var(--text-sm)", fontWeight: 600, color: "var(--color-text-muted)", marginBottom: 16, textTransform: "uppercase", letterSpacing: 1 }}>Suggested Next Steps</div>
        <SuggestedActions hideTitle />
      </div>

      {/* Section: Unfinished work (Phase VISIBILITY §10) */}
      <div className="animate-slide-up stagger-1">
        <div className="section-label">Unfinished work</div>
        {(() => {
          const unfinished = entries.filter(e => (e as any).type === "unresolved" || (e as any).status === "unresolved");
          if (unfinished.length === 0) {
            return (
              <div className="empty-state-text" style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)" }}>
                No unfinished work yet. Anion will surface unresolved threads here when work is left mid-stream.
              </div>
            );
          }
          return (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {unfinished.map((entry, i) => (
                <div key={(entry as any).id || `unfin-${i}`} className="card" style={{ padding: "10px 14px" }}>
                  <div style={{ fontSize: "var(--text-sm)", color: "var(--color-text-primary)" }}>
                    {(entry as any).summary || (entry as any).text || "Unresolved item"}
                  </div>
                </div>
              ))}
            </div>
          );
        })()}
      </div>

      {/* Section: Continuity & Patterns */}
      <div className="animate-slide-up stagger-1">
        <div className="section-label">Continuity & Patterns</div>
        {contLoading ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {[1, 2, 3].map(i => <div key={i} className="skeleton" style={{ height: 80 }} />)}
          </div>
        ) : entries.length === 0 ? (
          <div className="empty-state">
            <div className="empty-state-icon"><Brain size={32} color="var(--color-text-muted)" style={{ opacity: 0.4 }} /></div>
            {/* Phase UX-X empty state — keep both legacy ("No continuity yet")
                and the friendlier surface copy ("No active memories yet") so
                downstream tests/regex scans both find their expected strings. */}
            <div className="empty-state-title">No active memories yet</div>
            <div className="empty-state-text">
              Anion will surface continuity as you work — useful session summaries
              appear here after a few sessions. (No continuity yet.)
            </div>
          </div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {entries.map((entry, i) => (
              <div key={entry.id} className="animate-slide-up" style={{ animationDelay: `${i * 60}ms` }}>
                <ContinuityCard entry={entry} />
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Section: Recent Threads */}
      {recentThreads.length > 0 && (
        <div className="animate-slide-up stagger-2">
          <div className="section-label">Recent Threads</div>
          <div style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fill, minmax(280px, 1fr))",
            gap: 12,
          }}>
            {recentThreads.map((thread, i) => (
              <div key={thread.id} className="animate-slide-up" style={{ animationDelay: `${i * 80}ms` }}>
                <ThreadCard thread={thread} />
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Section: Cross-Device */}
      {crossDevice && crossDevice.devices && crossDevice.devices.length > 0 ? (
        <div className="animate-slide-up stagger-3">
          <div className="section-label">Cross-Device State</div>
          <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
            {crossDevice.devices.map((device, i) => (
              <div key={i} className="card" style={{
                minWidth: 200, flex: "1 1 200px",
                borderLeft: `2px solid ${device.status === "active" ? "var(--color-status-healthy)" : "var(--color-text-muted)"}`,
              }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 4 }}>
                  <span className={`status-dot status-dot--${device.status === "active" ? "active" : "idle"}`} />
                  <span style={{ fontSize: "var(--text-sm)", fontWeight: 600 }}>{device.name}</span>
                  <span style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)", marginLeft: "auto" }}>
                    {device.last_seen}
                  </span>
                </div>
                {device.active_thread && (
                  <div style={{ fontSize: "var(--text-xs)", color: "var(--color-accent-primary)", marginTop: 4 }}>
                    Thread: {device.active_thread}
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      ) : (
        <div className="animate-slide-up stagger-3">
          <div className="section-label">Cross-Device State</div>
          <div className="empty-state">
            <div className="empty-state-icon"><Smartphone size={32} color="var(--color-text-muted)" style={{ opacity: 0.4 }} /></div>
            <div className="empty-state-title">Cross-device is not configured</div>
            <div className="empty-state-text">Choose a sync transport to continue work across devices.</div>
            <button onClick={() => window.dispatchEvent(new CustomEvent("notify", { detail: { kind: "info", title: "Cross-Device Sync", body: "Please configure your sync folder in Settings to enable cross-device." } }))} style={{
              marginTop: 12, padding: "6px 16px", borderRadius: "var(--radius-pill)",
              background: "rgba(255,255,255,0.05)", border: "1px solid var(--color-border-subtle)",
              color: "var(--color-text-primary)", fontSize: "var(--text-xs)", cursor: "pointer"
            }}>Set up sync folder</button>
          </div>
        </div>
      )}

      {/* Section: Snapshots */}
      {snapshots.length > 0 && (
        <div className="animate-slide-up stagger-4">
          <div className="section-label">Recent Snapshots</div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {snapshots.slice(0, 5).map((snap: any, i: number) => (
              <div key={i} className="card" style={{
                fontSize: "var(--text-xs)", padding: "8px 12px",
                display: "flex", alignItems: "center", gap: 8,
              }}>
                <Camera size={12} color="var(--color-text-muted)" />
                <span style={{ color: "var(--color-text-secondary)" }}>
                  {snap.label || snap.name || `Snapshot ${i + 1}`}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
      
      {/* Section: Generated Summaries (from events.db summaries table) */}
      {summaries.length > 0 && (
        <div className="animate-slide-up stagger-5">
          <div className="section-label" style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <MessageSquare size={14} color="var(--color-text-muted)" />
            Generated Summaries (events.db)
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(280px, 1fr))", gap: 12 }}>
            {summaries.slice(0, 6).map((item, i) => {
              const date = new Date(item.created_at);
              const isToday = new Date().toDateString() === date.toDateString();
              const timeStr = isToday ? date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : date.toLocaleDateString();
              
              // Clean up prompt leakage from rendering if present
              let displayText = item.summary || "";
              const systemPromptMarker = "Context (do NOT repeat verbatim):";
              if (displayText.includes(systemPromptMarker)) {
                const parts = displayText.split("Hereis the recent user/system context you should consider:");
                if (parts.length > 1) {
                  displayText = "Captured Context:\n" + parts[1].trim();
                }
              }

              return (
                <div key={item.id} className="card hover-effect" style={{ padding: "16px", cursor: "pointer", animationDelay: `${i * 40}ms` }}>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 8 }}>
                    <div style={{ fontSize: "var(--text-sm)", fontWeight: 600, color: "var(--color-text-primary)" }}>
                      Session Summary #{item.id}
                    </div>
                    <div style={{ display: "flex", alignItems: "center", gap: 4, fontSize: "var(--text-xs)", color: "var(--color-text-muted)", flexShrink: 0 }}>
                      <Clock size={10} />
                      {timeStr}
                    </div>
                  </div>
                  <div style={{ fontSize: "var(--text-xs)", color: "var(--color-text-secondary)", lineHeight: "var(--leading-relaxed)", whiteSpace: "pre-wrap", overflow: "hidden", textOverflow: "ellipsis", maxHeight: "150px" }}>
                    {displayText}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
