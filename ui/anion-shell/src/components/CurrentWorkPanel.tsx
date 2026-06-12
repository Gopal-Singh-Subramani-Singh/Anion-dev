import React, { useState } from "react";
import { SemanticThread, Goal } from "../lib/types";
import { getSystemAwareness } from "../lib/api";
import {
  RotateCw,
  Search,
  Target,
  Sparkles,
  FileStack,
  Layers,
  Camera,
  Cloud,
  Activity,
} from "lucide-react";
import { usePolling } from "../hooks/usePolling";

interface CurrentWorkPanelProps {
  activeThread: SemanticThread | null;
  activeGoal: Goal | null;
  recentThought?: string;
  suggestion?: string;
  relatedFilesCount?: number;
  crossDeviceHint?: string;
  deepContextStatus?: string;
  snapshotAvailable?: boolean;
}

export function CurrentWorkPanel({
  activeThread,
  activeGoal,
  recentThought,
  suggestion,
  relatedFilesCount = 0,
  crossDeviceHint,
  deepContextStatus,
  snapshotAvailable,
}: CurrentWorkPanelProps) {
  const [visionStatus, setVisionStatus] = useState<"idle" | "scanning" | "done" | "error">("idle");
  const [bulletin, setBulletin] = useState<string>("");

  const runVisionScan = async () => {
    setVisionStatus("scanning");
    try {
      const data = await getSystemAwareness();
      setBulletin(data.situation_bulletin);
      setVisionStatus("done");
    } catch {
      setBulletin("Failed to scan system context.");
      setVisionStatus("error");
    }
  };

  // Initial scan after a small delay, then every 2 minutes (visibility-aware)
  React.useEffect(() => {
    const t = window.setTimeout(runVisionScan, 5000);
    return () => window.clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  usePolling(runVisionScan, 120_000, { immediate: false });

  const isThreadEmpty =
    !activeThread ||
    !activeThread.name ||
    activeThread.name === "No active thread yet" ||
    activeThread.name.toLowerCase().includes("unknown");

  // Empty state
  if (isThreadEmpty && !activeGoal && !recentThought) {
    return (
      <div id="current-work-panel" className="current-work">
        <div className="current-work__label">Current Work</div>
        <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
          <span style={{ fontSize: "var(--text-sm)", color: "var(--color-text-secondary)" }}>
            No semantic threads yet.
          </span>
          <span style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)" }}>
            Open or edit files and Anion will group your work automatically.
          </span>
        </div>
      </div>
    );
  }

  return (
    <div id="current-work-panel" className="current-work">
      <div className="current-work__label">Current Work</div>
      <div className="current-work__row">
        {/* Active thread */}
        <div className="signal">
          <span className="status-dot status-dot--active" aria-hidden="true" />
          <span className="signal__label">Thread</span>
          <span
            className="signal__value signal__value--accent"
            style={{
              maxWidth: 220,
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
            }}
            title={isThreadEmpty ? "No active thread" : activeThread!.name}
          >
            {isThreadEmpty ? "No active thread" : activeThread!.name}
          </span>
        </div>

        {activeGoal && (
          <>
            <span className="divider divider--v" aria-hidden="true" />
            <div className="signal" title={activeGoal.title}>
              <Target size={12} className="signal__icon" />
              <span
                className="signal__value"
                style={{
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                  maxWidth: 200,
                }}
              >
                {activeGoal.title}
              </span>
              <span
                className="mono tabular"
                style={{
                  fontSize: "var(--text-2xs)",
                  color: "var(--color-text-muted)",
                }}
              >
                {activeGoal.progress}%
              </span>
            </div>
          </>
        )}

        {/* Vision status / continuity thought (mutually exclusive) */}
        <div
          style={{
            flex: 1,
            minWidth: 120,
            display: "flex",
            alignItems: "center",
            gap: "var(--spacing-3)",
          }}
        >
          {visionStatus !== "idle" && (
            <span
              className={`pill pill--sm ${
                visionStatus === "error" ? "pill--error" : "pill--healthy"
              }`}
              style={{
                maxWidth: 360,
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
              }}
              title={bulletin || ""}
            >
              {visionStatus === "scanning" ? (
                <>
                  <RotateCw size={9} className="spin" /> Scanning…
                </>
              ) : (
                bulletin
              )}
            </span>
          )}

          {recentThought && visionStatus === "idle" && (
            <span
              style={{
                color: "var(--color-text-muted)",
                fontSize: "var(--text-xs)",
                fontStyle: "italic",
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
              }}
              title={recentThought}
            >
              Continuity: {recentThought}
            </span>
          )}
        </div>

        {suggestion && (
          <>
            <span className="divider divider--v" aria-hidden="true" />
            <div className="signal">
              <Sparkles size={12} className="signal__icon" />
              <span className="signal__label">Suggestion</span>
              <span
                className="signal__value signal__value--accent"
                style={{
                  maxWidth: 220,
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
                title={suggestion}
              >
                {suggestion}
              </span>
            </div>
          </>
        )}

        {relatedFilesCount > 0 && (
          <>
            <span className="divider divider--v" aria-hidden="true" />
            <div className="signal">
              <FileStack size={12} className="signal__icon" />
              <span className="signal__label">Files</span>
              <span className="mono tabular signal__value">{relatedFilesCount}</span>
            </div>
          </>
        )}

        {deepContextStatus && (
          <>
            <span className="divider divider--v" aria-hidden="true" />
            <div className="signal">
              <Layers size={12} className="signal__icon" />
              <span className="signal__value signal__value--info">{deepContextStatus}</span>
            </div>
          </>
        )}

        {snapshotAvailable && (
          <>
            <span className="divider divider--v" aria-hidden="true" />
            <div className="signal">
              <Camera size={12} className="signal__icon" />
              <span className="signal__value signal__value--active">Snapshot</span>
            </div>
          </>
        )}

        {crossDeviceHint && (
          <>
            <span className="divider divider--v" aria-hidden="true" />
            <div className="signal">
              <Cloud size={12} className="signal__icon" />
              <span className="signal__value signal__value--warning">{crossDeviceHint}</span>
            </div>
          </>
        )}

        {/* Awareness Scan */}
        <button
          type="button"
          className="btn btn--accent-soft btn--sm"
          onClick={runVisionScan}
          disabled={visionStatus === "scanning"}
          title="Analyze on-screen context"
          aria-label="Run awareness scan"
        >
          {visionStatus === "scanning" ? (
            <>
              <RotateCw size={12} className="spin" /> Scanning
            </>
          ) : (
            <>
              <Search size={12} /> Awareness
            </>
          )}
        </button>

        {/* Workspace badge */}
        {activeThread?.workspace && (
          <span className="pill pill--sm" title={`Workspace: ${activeThread.workspace}`}>
            <Activity size={10} />
            {activeThread.workspace}
          </span>
        )}
      </div>
    </div>
  );
}
