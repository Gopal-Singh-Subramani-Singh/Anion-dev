import React, { useEffect, useState } from "react";
import { Sun, Moon, Cloud, Cpu, HardDrive, MemoryStick, Zap } from "lucide-react";
import { Widget } from "./Widget";
import { WidgetInstance } from "../../../hooks/useWidgetLayout";
import { usePolling } from "../../../hooks/usePolling";
import { rpc, API_BASE } from "../../../lib/api";

interface SharedProps {
  instance: WidgetInstance;
  editing: boolean;
  onRemove: () => void;
  onMoveUp: () => void;
  onMoveDown: () => void;
  onSpanChange: (span: 1 | 2 | 3 | 4) => void;
  onUpdateConfig: (patch: Record<string, any>) => void;
}

// ─────────────────────────────────────────────────────────
// GreetingWidget
// ─────────────────────────────────────────────────────────
export function GreetingWidget(props: SharedProps) {
  const [now, setNow] = useState(new Date());
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 30_000);
    return () => clearInterval(id);
  }, []);

  const hour = now.getHours();
  const greeting =
    hour < 5 ? "Burning the midnight oil"
      : hour < 12 ? "Good morning"
      : hour < 17 ? "Good afternoon"
      : hour < 22 ? "Good evening"
      : "Late night";

  const icon = hour < 6 || hour >= 19 ? <Moon size={14} /> : <Sun size={14} />;
  const dateLine = now.toLocaleDateString(undefined, {
    weekday: "long",
    month: "long",
    day: "numeric",
  });

  const name = (props.instance.config?.name || "").trim();

  return (
    <Widget
      {...props}
      icon={icon}
      title={
        <span>
          {greeting}
          {name && (
            <>
              ,&nbsp;<span className="widget__accent">{name}</span>
            </>
          )}
        </span>
      }
      subtitle={dateLine}
      settings={
        <div className="widget-settings">
          <label className="widget-settings__label">Display name</label>
          <input
            className="widget-settings__input"
            placeholder="Your name (optional)"
            value={name}
            onChange={(e) => props.onUpdateConfig({ name: e.target.value })}
          />
        </div>
      }
    >
      <p className="widget-greeting__line">
        ARIA is ready. Tap the mic at the bottom to talk, or just type.
      </p>
    </Widget>
  );
}

// ─────────────────────────────────────────────────────────
// ClockWidget
// ─────────────────────────────────────────────────────────
export function ClockWidget(props: SharedProps) {
  const [now, setNow] = useState(new Date());
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(id);
  }, []);

  const tz = props.instance.config?.timezone as string | undefined;
  const fmt = (opts: Intl.DateTimeFormatOptions) =>
    now.toLocaleString(undefined, { ...opts, timeZone: tz || undefined });

  const time = fmt({ hour: "2-digit", minute: "2-digit", hour12: false });
  const seconds = fmt({ second: "2-digit" });
  const date = fmt({ weekday: "short", month: "short", day: "numeric" });

  return (
    <Widget
      {...props}
      title="Time"
      subtitle={tz || Intl.DateTimeFormat().resolvedOptions().timeZone}
      settings={
        <div className="widget-settings">
          <label className="widget-settings__label">Timezone (IANA)</label>
          <input
            className="widget-settings__input"
            placeholder="e.g. Europe/London"
            value={tz || ""}
            onChange={(e) => props.onUpdateConfig({ timezone: e.target.value || null })}
          />
          <p className="widget-settings__hint">
            Leave blank to use the system timezone.
          </p>
        </div>
      }
    >
      <div className="widget-clock">
        <div className="widget-clock__time mono tabular">
          {time}
          <span className="widget-clock__seconds">:{seconds}</span>
        </div>
        <div className="widget-clock__date">{date}</div>
      </div>
    </Widget>
  );
}

// ─────────────────────────────────────────────────────────
// SystemWidget — CPU / RAM / disk
// ─────────────────────────────────────────────────────────
interface SystemMetrics {
  cpu_percent?: number;
  memory_percent?: number;
  disk_percent?: number;
  load_avg_1m?: number;
}

export function SystemWidget(props: SharedProps) {
  const [m, setM] = useState<SystemMetrics>({});

  const tick = async () => {
    // Primary: /api/system — realtime cpu/mem/disk/load.
    try {
      const res = await fetch(`${API_BASE}/api/system`);
      if (res.ok) {
        const json = await res.json();
        if (json?.ok && json?.data) {
          const d = json.data;
          setM({
            cpu_percent: numberish(d.cpu_percent),
            memory_percent: numberish(d.memory_percent),
            disk_percent: numberish(d.disk_percent),
            load_avg_1m: numberish(d.load_avg_1m),
          });
          return;
        }
      }
    } catch {}
    // Fallback: /api/os — always available, gives memory% + load + processes
    // (used until the bridge restart picks up /api/system).
    try {
      const res = await fetch(`${API_BASE}/api/os`);
      const json = await res.json();
      if (json?.ok && json?.data) {
        const d = json.data;
        setM({
          cpu_percent: undefined,
          memory_percent: numberish(d.mem_used_percent),
          disk_percent: undefined,
          load_avg_1m: numberish(d.load1),
        });
      }
    } catch {}
  };
  usePolling(tick, 5000);

  return (
    <Widget {...props} icon={<Cpu size={14} />} title="System">
      <div className="widget-system">
        <Bar icon={<Cpu size={12} />} label="CPU" value={m.cpu_percent} />
        <Bar icon={<MemoryStick size={12} />} label="Memory" value={m.memory_percent} />
        <Bar icon={<HardDrive size={12} />} label="Disk" value={m.disk_percent} />
        {m.load_avg_1m !== undefined && (
          <div className="widget-system__load mono">
            load 1m · {m.load_avg_1m.toFixed(2)}
          </div>
        )}
      </div>
    </Widget>
  );
}

function Bar({
  icon,
  label,
  value,
}: {
  icon: React.ReactNode;
  label: string;
  value: number | undefined;
}) {
  const pct = typeof value === "number" ? Math.max(0, Math.min(100, value)) : null;
  const tone = pct === null ? "idle" : pct < 60 ? "ok" : pct < 85 ? "warn" : "hot";
  return (
    <div className={`widget-bar widget-bar--${tone}`}>
      <span className="widget-bar__icon">{icon}</span>
      <span className="widget-bar__label">{label}</span>
      <span className="widget-bar__track">
        <span
          className="widget-bar__fill"
          style={{ width: pct === null ? "0%" : `${pct}%` }}
        />
      </span>
      <span className="widget-bar__value mono tabular">
        {pct === null ? "—" : `${pct.toFixed(0)}%`}
      </span>
    </div>
  );
}

function numberish(v: any): number | undefined {
  if (typeof v === "number") return v;
  if (typeof v === "string" && !isNaN(parseFloat(v))) return parseFloat(v);
  return undefined;
}

// ─────────────────────────────────────────────────────────
// QuickActionsWidget — 4 customizable RPC buttons
// ─────────────────────────────────────────────────────────
interface QAItem {
  label: string;
  op: string;
}

const DEFAULT_ACTIONS: QAItem[] = [
  { label: "Snapshot", op: "snapshot" },
  { label: "Triage", op: "triage" },
  { label: "Cleanup", op: "cleanup_threads" },
  { label: "Boost", op: "boost_compute" },
];

export function QuickActionsWidget(props: SharedProps) {
  const actions: QAItem[] = props.instance.config?.actions || DEFAULT_ACTIONS;
  const [pulse, setPulse] = useState<string | null>(null);

  const run = async (a: QAItem) => {
    setPulse(a.op);
    try {
      await rpc(a.op);
    } catch {}
    window.setTimeout(() => setPulse(null), 600);
  };

  return (
    <Widget
      {...props}
      icon={<Zap size={14} />}
      title="Quick actions"
      settings={
        <div className="widget-settings">
          <label className="widget-settings__label">Actions (label · op, one per line)</label>
          <textarea
            className="widget-settings__input widget-settings__input--ta"
            value={actions.map((a) => `${a.label} · ${a.op}`).join("\n")}
            onChange={(e) => {
              const next = e.target.value
                .split("\n")
                .map((l) => l.trim())
                .filter(Boolean)
                .map((l) => {
                  const [label, op] = l.split("·").map((s) => s.trim());
                  return { label: label || op || "?", op: op || "" };
                })
                .filter((a) => a.op);
              props.onUpdateConfig({ actions: next });
            }}
          />
          <p className="widget-settings__hint">
            Calls <code className="mono">/api/rpc</code> with the given op.
          </p>
        </div>
      }
    >
      <div className="widget-quick-actions">
        {actions.map((a) => (
          <button
            key={a.op}
            type="button"
            className={`widget-quick-actions__btn${pulse === a.op ? " widget-quick-actions__btn--pulse" : ""}`}
            onClick={() => run(a)}
          >
            <span className="widget-quick-actions__label">{a.label}</span>
            <span className="widget-quick-actions__op mono">{a.op}</span>
          </button>
        ))}
      </div>
    </Widget>
  );
}

// Re-export for tree-shake friendliness
export const _IconSentinel = Cloud; // keep lucide import alive
