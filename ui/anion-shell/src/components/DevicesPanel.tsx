/* ═══════════════════════════════════════════════════════════════════════════
   DevicesPanel — Phase Cx-A/D
   ═══════════════════════════════════════════════════════════════════════════
   A slide-over panel for the LAN-discovery + pair UX. Three sections:

     1. Self card — name, fingerprint, discovery on/off toggle
     2. Peers — discovered devices with a Pair CTA each
     3. Active flows — pending pairings showing PIN to enter / read
     4. Timeline — recent discovery + pair events (filterable)

   Conventions
   -----------
   - Solid surface panel (per MASTER design rules — no glass on chrome).
   - Right-edge slide via framer-motion. Backdrop dims + blurs (glass is OK
     for the floating layer).
   - Polls /api/cross_device/peers and /timeline every 4 s while open.
   - Pair PIN input is visible; users explicitly choose to trust.
   - Failure modes (mismatch / expired / network) are surfaced inline.
   ═══════════════════════════════════════════════════════════════════════════ */

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  X,
  Radar,
  Wifi,
  WifiOff,
  Laptop,
  Monitor,
  Server,
  ShieldCheck,
  ShieldAlert,
  KeyRound,
  Trash2,
  Check,
  Clock,
  RefreshCw,
  AlertCircle,
  Lock,
  ListFilter,
  Activity as ActivityIcon,
} from "lucide-react";
import { usePolling } from "../hooks/usePolling";
import {
  getCrossDevicePeers,
  getCrossDevicePairs,
  getCrossDeviceTimeline,
  startCrossDeviceDiscovery,
  stopCrossDeviceDiscovery,
  announceCrossDevicePresence,
  initiateCrossDevicePair,
  confirmCrossDevicePair,
  cancelCrossDevicePair,
  forgetCrossDevicePeer,
  getCrossDeviceSettings,
  setCrossDeviceLocalOnly,
  getCrossDeviceAudit,
  connectCrossDeviceEventStream,
} from "../lib/api";
import {
  CrossDevicePeer,
  CrossDevicePairFlow,
  CrossDevicePeersResponse,
  CrossDevicePairsResponse,
  CrossDeviceTimelineEvent,
  CrossDeviceTimelineResponse,
  CrossDeviceSettings as CrossDeviceSettingsT,
  CrossDeviceAuditEvent,
  PairState,
} from "../lib/types";

// ─── Visual helpers ──────────────────────────────────────────────────────────

function deviceIcon(role: string, size = 16): React.ReactNode {
  const r = (role || "").toLowerCase();
  if (r === "laptop") return <Laptop size={size} strokeWidth={2} />;
  if (r === "server") return <Server size={size} strokeWidth={2} />;
  return <Monitor size={size} strokeWidth={2} />;
}

function trustBadge(level: 0 | 1 | 2): React.ReactNode {
  if (level >= 2)
    return (
      <span className="devices-pill devices-pill--ok">
        <ShieldCheck size={11} /> Trusted
      </span>
    );
  if (level === 1)
    return (
      <span className="devices-pill devices-pill--info">
        <ShieldCheck size={11} /> Limited
      </span>
    );
  return (
    <span className="devices-pill devices-pill--muted">
      <ShieldAlert size={11} /> Unpaired
    </span>
  );
}

function relativeAge(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86_400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86_400)}d ago`;
}

function describeKind(kind: string): { label: string; tone: string } {
  const tones: Record<string, string> = {
    "peer.discovered": "info",
    "peer.left": "muted",
    "peer.forgotten": "muted",
    "pair.initiated": "info",
    "pair.incoming": "info",
    "pair.trusted": "ok",
    "pair.rejected": "error",
    "pair.expired": "warning",
    "pair.cancelled": "muted",
    "discovery.started": "ok",
    "discovery.stopped": "muted",
  };
  const labels: Record<string, string> = {
    "peer.discovered": "Peer discovered",
    "peer.left": "Peer disconnected",
    "peer.forgotten": "Peer forgotten",
    "pair.initiated": "Pair started",
    "pair.incoming": "Incoming pair request",
    "pair.trusted": "Device trusted",
    "pair.rejected": "Pair rejected",
    "pair.expired": "PIN expired",
    "pair.cancelled": "Pair cancelled",
    "discovery.started": "Discovery on",
    "discovery.stopped": "Discovery off",
  };
  return {
    label: labels[kind] || kind,
    tone: tones[kind] || "muted",
  };
}

// ─── Pair card ───────────────────────────────────────────────────────────────

interface PairCardProps {
  flow: CrossDevicePairFlow;
  peerName?: string;
  onCancel: (pairId: string) => void;
  onConfirm: (pairId: string, pin: string) => Promise<{ ok: boolean; error?: string }>;
}

function PairCard({ flow, peerName, onCancel, onConfirm }: PairCardProps) {
  const [pinInput, setPinInput] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const submit = useCallback(async () => {
    if (!pinInput.trim() || submitting) return;
    setSubmitting(true);
    setError(null);
    const result = await onConfirm(flow.pair_id, pinInput.trim());
    setSubmitting(false);
    if (!result.ok) {
      setError(result.error || "Confirm failed");
    } else {
      setPinInput("");
    }
  }, [pinInput, submitting, onConfirm, flow.pair_id]);

  const isPending = flow.state === "pending";
  const isOutgoing = flow.direction === "outgoing";

  return (
    <div className={`devices-pair devices-pair--${flow.state}`} data-pair-id={flow.pair_id}>
      <div className="devices-pair__header">
        <div className="devices-pair__title">
          <KeyRound size={14} />
          <span>{isOutgoing ? "Outgoing pair" : "Incoming pair"}</span>
          <span className="devices-pair__peer">
            · {peerName || flow.peer_id}
          </span>
        </div>
        <span className={`devices-pill devices-pill--${pairTone(flow.state)}`}>
          {pairLabel(flow.state)}
        </span>
      </div>

      {isPending && (
        <>
          <div className="devices-pair__pin-block">
            <div className="devices-pair__pin-label">
              {isOutgoing
                ? "Read this PIN to the other device"
                : "Type the PIN shown on the other device"}
            </div>
            {isOutgoing ? (
              <div className="devices-pair__pin-display mono">{flow.pin}</div>
            ) : (
              <input
                aria-label="Pair PIN"
                inputMode="numeric"
                pattern="[0-9]{6}"
                maxLength={6}
                placeholder="••••••"
                value={pinInput}
                onChange={(e) =>
                  setPinInput(e.target.value.replace(/\D/g, "").slice(0, 6))
                }
                onKeyDown={(e) => {
                  if (e.key === "Enter") submit();
                }}
                className="devices-pair__pin-input mono"
              />
            )}
          </div>

          {error && (
            <div className="devices-pair__error">
              <AlertCircle size={12} /> {error}
            </div>
          )}

          <div className="devices-pair__actions">
            {!isOutgoing && (
              <button
                type="button"
                className="btn btn--primary btn--sm"
                onClick={submit}
                disabled={pinInput.length !== 6 || submitting}
              >
                <Check size={12} /> Confirm pairing
              </button>
            )}
            <button
              type="button"
              className="btn btn--secondary btn--sm"
              onClick={() => onCancel(flow.pair_id)}
              disabled={submitting}
            >
              Cancel
            </button>
          </div>
        </>
      )}

      {!isPending && flow.error && (
        <div className="devices-pair__error">
          <AlertCircle size={12} /> {flow.error}
        </div>
      )}
    </div>
  );
}

function pairTone(state: PairState): string {
  if (state === "trusted") return "ok";
  if (state === "rejected" || state === "expired") return "error";
  if (state === "pending") return "info";
  return "muted";
}
function pairLabel(state: PairState): string {
  return state.charAt(0).toUpperCase() + state.slice(1);
}

// ─── Main panel ──────────────────────────────────────────────────────────────

export interface DevicesPanelProps {
  open: boolean;
  onClose: () => void;
}

export function DevicesPanel({ open, onClose }: DevicesPanelProps) {
  const [peersResp, setPeersResp] = useState<CrossDevicePeersResponse>({
    peers: [],
    running: false,
  });
  const [pairsResp, setPairsResp] = useState<CrossDevicePairsResponse>({
    pairs: [],
  });
  const [timelineResp, setTimelineResp] = useState<CrossDeviceTimelineResponse>({
    events: [],
    stats: { healthy: false, count: 0 },
  });
  const [settings, setSettings] = useState<CrossDeviceSettingsT>({
    local_only: false,
    thread_sync_excluded: [],
  });
  const [auditEvents, setAuditEvents] = useState<CrossDeviceAuditEvent[]>([]);
  const [activeTab, setActiveTab] = useState<"activity" | "audit">("activity");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Single fetcher for all feeds
  const refreshAll = useCallback(async () => {
    try {
      const [peers, pairs, timeline, sett] = await Promise.all([
        getCrossDevicePeers(),
        getCrossDevicePairs(),
        getCrossDeviceTimeline({ limit: 30 }),
        getCrossDeviceSettings(),
      ]);
      setPeersResp(peers);
      setPairsResp(pairs);
      setTimelineResp(timeline);
      setSettings(sett);
      setLoadError(null);
    } catch (e: any) {
      setLoadError(String(e?.message || e));
    }
  }, []);

  const refreshAudit = useCallback(async () => {
    try {
      const a = await getCrossDeviceAudit(100);
      setAuditEvents(a.events || []);
    } catch {}
  }, []);

  // First fetch on open + poll while open
  useEffect(() => {
    if (open) {
      refreshAll();
      refreshAudit();
    }
  }, [open, refreshAll, refreshAudit]);

  // Polling fallback when SSE is unavailable; kept short interval because
  // EventSource registers async and the first event may take a beat.
  usePolling(open ? refreshAll : (() => Promise.resolve()), 4000);

  // Live SSE consumer — when an event arrives we refresh feeds. This keeps
  // the panel reactive even on networks where polling alone would lag.
  useEffect(() => {
    if (!open) return;
    const es = connectCrossDeviceEventStream((kind) => {
      // Lightweight refresh; full refresh is fine because the bridge
      // returns these endpoints in <2 ms locally.
      refreshAll();
      // Audit only refreshed when audit tab is visible.
      if (kind.startsWith("device.") || kind.startsWith("sync.")) {
        refreshAudit();
      }
    });
    return () => {
      try {
        es?.close();
      } catch {}
    };
  }, [open, refreshAll, refreshAudit]);

  // Esc to close
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  // ── Action handlers ──
  const toggleDiscovery = useCallback(async () => {
    setBusy(true);
    if (peersResp.running) {
      await stopCrossDeviceDiscovery();
    } else {
      await startCrossDeviceDiscovery();
    }
    await refreshAll();
    setBusy(false);
  }, [peersResp.running, refreshAll]);

  const announceNow = useCallback(async () => {
    setBusy(true);
    await announceCrossDevicePresence();
    await refreshAll();
    setBusy(false);
  }, [refreshAll]);

  const initiatePair = useCallback(
    async (peerId: string) => {
      setBusy(true);
      const result = await initiateCrossDevicePair(peerId);
      await refreshAll();
      setBusy(false);
      if (!result.ok && result.error) {
        setLoadError(result.error);
      }
    },
    [refreshAll],
  );

  const confirmPair = useCallback(
    async (pairId: string, pin: string) => {
      const result = await confirmCrossDevicePair(pairId, pin);
      await refreshAll();
      return { ok: !!result.ok, error: result.error };
    },
    [refreshAll],
  );

  const cancelPair = useCallback(
    async (pairId: string) => {
      await cancelCrossDevicePair(pairId);
      await refreshAll();
    },
    [refreshAll],
  );

  const forgetPeer = useCallback(
    async (peerId: string) => {
      setBusy(true);
      await forgetCrossDevicePeer(peerId);
      await refreshAll();
      setBusy(false);
    },
    [refreshAll],
  );

  const toggleLocalOnly = useCallback(async () => {
    setBusy(true);
    const next = !settings.local_only;
    const result = await setCrossDeviceLocalOnly(next);
    setSettings(result);
    await refreshAll();
    setBusy(false);
  }, [settings.local_only, refreshAll]);

  // Map peer_id → peer for pair-flow display.
  const peerMap = useMemo(() => {
    const m: Record<string, CrossDevicePeer> = {};
    peersResp.peers.forEach((p) => (m[p.device_id] = p));
    return m;
  }, [peersResp.peers]);

  const activePairs = pairsResp.pairs.filter((f) => f.state === "pending");
  const completedPairs = pairsResp.pairs.filter(
    (f) => f.state !== "pending" && f.state !== "idle",
  );

  return (
    <AnimatePresence>
      {open && (
        <>
          <motion.div
            className="devices-backdrop"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.2 }}
            onMouseDown={(e) => {
              if (e.target === e.currentTarget) onClose();
            }}
          />
          <motion.aside
            role="dialog"
            aria-modal="true"
            aria-label="Devices"
            className="devices-panel"
            initial={{ x: 480, opacity: 0 }}
            animate={{ x: 0, opacity: 1 }}
            exit={{ x: 480, opacity: 0 }}
            transition={{ type: "spring", stiffness: 320, damping: 32 }}
          >
            {/* Header */}
            <header className="devices-panel__header">
              <div className="devices-panel__title">
                <Radar size={16} className="devices-panel__title-icon" />
                <span>Devices</span>
              </div>
              <button
                type="button"
                className="icon-btn icon-btn--circle"
                onClick={onClose}
                aria-label="Close devices panel"
              >
                <X size={14} />
              </button>
            </header>

            {/* Body — scrollable */}
            <div className="devices-panel__body">
              {/* Self / discovery toggle */}
              <section className="devices-section">
                <div className="devices-self">
                  <div className="devices-self__row">
                    <div className="devices-self__icon">
                      {deviceIcon(peersResp.self?.device_role || "desktop", 18)}
                    </div>
                    <div className="devices-self__meta">
                      <div className="devices-self__name">
                        {peersResp.self?.device_name || "This device"}
                      </div>
                      <div className="devices-self__sub mono">
                        {peersResp.self?.fingerprint || "—"} ·{" "}
                        port {peersResp.self?.port ?? "—"}
                      </div>
                    </div>
                    <span
                      className={`devices-pill devices-pill--${
                        peersResp.running ? "ok" : "muted"
                      }`}
                    >
                      {peersResp.running ? (
                        <>
                          <Wifi size={11} /> Discovering
                        </>
                      ) : (
                        <>
                          <WifiOff size={11} /> Off
                        </>
                      )}
                    </span>
                  </div>
                  <div className="devices-self__actions">
                    <button
                      type="button"
                      className={`btn btn--sm ${
                        peersResp.running ? "btn--secondary" : "btn--primary"
                      }`}
                      onClick={toggleDiscovery}
                      disabled={busy || settings.local_only}
                      title={
                        settings.local_only
                          ? "Local-only mode is on — disable it first"
                          : undefined
                      }
                    >
                      {peersResp.running ? (
                        <>
                          <WifiOff size={12} /> Stop discovery
                        </>
                      ) : (
                        <>
                          <Radar size={12} /> Start discovery
                        </>
                      )}
                    </button>
                    <button
                      type="button"
                      className="btn btn--ghost btn--sm"
                      onClick={announceNow}
                      disabled={busy || !peersResp.running || settings.local_only}
                      title="Send a HELLO frame now"
                    >
                      <RefreshCw size={12} /> Announce
                    </button>
                  </div>
                </div>
              </section>

              {/* Privacy settings */}
              <section className="devices-section">
                <h2 className="devices-section__title">Privacy</h2>
                <div className="devices-settings">
                  <label className="devices-settings__row">
                    <div className="devices-settings__label">
                      <Lock size={13} />
                      <div>
                        <div className="devices-settings__title">
                          Local only
                        </div>
                        <div className="devices-settings__desc">
                          Block all cross-device discovery and sync. Pair
                          flows are also disabled.
                        </div>
                      </div>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={settings.local_only}
                      aria-label="Local-only mode: block cross-device discovery and sync"
                      onClick={toggleLocalOnly}
                      disabled={busy}
                      className={`devices-toggle${
                        settings.local_only ? " devices-toggle--on" : ""
                      }`}
                    >
                      <span className="devices-toggle__thumb" />
                    </button>
                  </label>
                  {settings.thread_sync_excluded.length > 0 && (
                    <div className="devices-settings__excluded">
                      <span className="devices-settings__excluded-label">
                        Threads excluded from sync ·{" "}
                        {settings.thread_sync_excluded.length}
                      </span>
                    </div>
                  )}
                </div>
              </section>

              {/* Active pair flows */}
              {activePairs.length > 0 && (
                <section className="devices-section">
                  <h2 className="devices-section__title">In progress</h2>
                  <div className="devices-pairs">
                    {activePairs.map((flow) => (
                      <PairCard
                        key={flow.pair_id}
                        flow={flow}
                        peerName={peerMap[flow.peer_id]?.device_name}
                        onCancel={cancelPair}
                        onConfirm={confirmPair}
                      />
                    ))}
                  </div>
                </section>
              )}

              {/* Peers */}
              <section className="devices-section">
                <h2 className="devices-section__title">
                  Peers
                  <span className="devices-section__count">
                    {peersResp.peers.length}
                  </span>
                </h2>
                {peersResp.peers.length === 0 ? (
                  <div className="devices-empty">
                    {peersResp.running
                      ? "Listening for nearby Anion installs…"
                      : "Discovery is off. Start it to see other devices on this network."}
                  </div>
                ) : (
                  <ul className="devices-peer-list">
                    {peersResp.peers.map((peer) => (
                      <li key={peer.device_id} className="devices-peer">
                        <div className="devices-peer__icon">
                          {deviceIcon(peer.device_role)}
                        </div>
                        <div className="devices-peer__meta">
                          <div className="devices-peer__name">
                            {peer.device_name}
                            {trustBadge(peer.trust_level)}
                            {peer.pubkey_b64 && (
                              <span
                                className="devices-pill devices-pill--info"
                                title="Encrypted channel"
                              >
                                <Lock size={11} /> E2E
                              </span>
                            )}
                          </div>
                          <div className="devices-peer__sub mono">
                            {peer.fingerprint} · {peer.address || "—"} ·{" "}
                            seen {relativeAge(peer.age_seconds)}
                          </div>
                        </div>
                        <div className="devices-peer__actions">
                          {peer.trust_level >= 2 ? (
                            <button
                              type="button"
                              className="btn btn--ghost btn--sm"
                              onClick={() => forgetPeer(peer.device_id)}
                              disabled={busy}
                              title="Remove trust"
                            >
                              <Trash2 size={12} /> Forget
                            </button>
                          ) : (
                            <button
                              type="button"
                              className="btn btn--primary btn--sm"
                              onClick={() => initiatePair(peer.device_id)}
                              disabled={busy}
                            >
                              <KeyRound size={12} /> Pair
                            </button>
                          )}
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </section>

              {/* Activity / Audit (tabbed) */}
              <section className="devices-section">
                <div className="devices-tabs" role="tablist">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeTab === "activity"}
                    className={`devices-tab${
                      activeTab === "activity" ? " devices-tab--active" : ""
                    }`}
                    onClick={() => setActiveTab("activity")}
                  >
                    <ActivityIcon size={11} /> Activity
                    <span className="devices-section__count">
                      {timelineResp.stats.count || 0}
                    </span>
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeTab === "audit"}
                    className={`devices-tab${
                      activeTab === "audit" ? " devices-tab--active" : ""
                    }`}
                    onClick={() => {
                      setActiveTab("audit");
                      refreshAudit();
                    }}
                  >
                    <ListFilter size={11} /> Audit
                    <span className="devices-section__count">
                      {auditEvents.length}
                    </span>
                  </button>
                </div>
                {activeTab === "activity" ? (
                  timelineResp.events.length === 0 ? (
                    <div className="devices-empty">No activity yet.</div>
                  ) : (
                    <ol className="devices-timeline">
                      {timelineResp.events.map((evt) => {
                        const k = describeKind(evt.kind);
                        return (
                          <li
                            key={evt.id}
                            className={`devices-timeline__item devices-timeline__item--${k.tone}`}
                          >
                            <div className="devices-timeline__dot" aria-hidden="true" />
                            <div className="devices-timeline__body">
                              <div className="devices-timeline__line">
                                <span className="devices-timeline__label">
                                  {k.label}
                                </span>
                                {evt.peer_name && (
                                  <span className="devices-timeline__peer">
                                    · {evt.peer_name}
                                  </span>
                                )}
                              </div>
                              <div className="devices-timeline__sub mono">
                                {relativeAge(evt.age_seconds)}
                                {evt.payload?.address ? ` · ${evt.payload.address}` : ""}
                              {evt.payload?.reason ? ` · ${evt.payload.reason}` : ""}
                            </div>
                          </div>
                        </li>
                      );
                    })}
                  </ol>
                  )
                ) : auditEvents.length === 0 ? (
                  <div className="devices-empty">
                    No audit events. Sync activity will show up here.
                  </div>
                ) : (
                  <ol className="devices-timeline">
                    {auditEvents.slice(0, 50).map((evt) => {
                      const k = describeKind(evt.kind);
                      return (
                        <li
                          key={`${evt.source || "tl"}-${evt.id}`}
                          className={`devices-timeline__item devices-timeline__item--${k.tone}`}
                        >
                          <div className="devices-timeline__dot" aria-hidden="true" />
                          <div className="devices-timeline__body">
                            <div className="devices-timeline__line">
                              <span className="devices-timeline__label">
                                {k.label}
                              </span>
                              {evt.peer_name && (
                                <span className="devices-timeline__peer">
                                  · {evt.peer_name}
                                </span>
                              )}
                              {evt.source && (
                                <span className="devices-pill devices-pill--muted devices-timeline__source">
                                  {evt.source}
                                </span>
                              )}
                            </div>
                            <div className="devices-timeline__sub mono">
                              {evt.relative || relativeAge(evt.age_seconds)} ago
                              {evt.payload?.category
                                ? ` · ${evt.payload.category}`
                                : ""}
                            </div>
                          </div>
                        </li>
                      );
                    })}
                  </ol>
                )}
              </section>

              {/* Completed pairs (collapsed history) */}
              {completedPairs.length > 0 && (
                <section className="devices-section">
                  <h2 className="devices-section__title">Recent pair flows</h2>
                  <ul className="devices-flow-history">
                    {completedPairs.slice(0, 6).map((flow) => (
                      <li
                        key={flow.pair_id}
                        className={`devices-flow-history__item devices-flow-history__item--${pairTone(
                          flow.state,
                        )}`}
                      >
                        <span className="devices-flow-history__peer">
                          {peerMap[flow.peer_id]?.device_name || flow.peer_id}
                        </span>
                        <span className="devices-flow-history__state">
                          {pairLabel(flow.state)}
                        </span>
                        {flow.error && (
                          <span className="devices-flow-history__error">
                            {flow.error}
                          </span>
                        )}
                      </li>
                    ))}
                  </ul>
                </section>
              )}

              {loadError && (
                <div className="devices-load-error" role="status">
                  <AlertCircle size={13} />
                  <span>Bridge offline or panel can't reach the daemon.</span>
                </div>
              )}
            </div>
          </motion.aside>
        </>
      )}
    </AnimatePresence>
  );
}
