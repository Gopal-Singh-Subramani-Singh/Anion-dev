import React, { useState, useEffect, useCallback, useMemo } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  Search, RotateCw, Globe, Box, Settings, Play, Database, CheckCircle2,
  Activity, Cpu, ChevronDown, Cloud, HardDrive, Download, Trash2, LogIn,
  AlertTriangle,
} from "lucide-react";
import { ModelCard, ModelInfo } from "../components/ModelCard";
import {
  getAvailableModels,
  getCloudStatus,
  installModel,
  deleteModel,
  assignModelRole,
  restoreModelDefaults,
  refreshModelLibrary,
  refreshCloudModels,
  testModel,
  ollamaSignIn,
  CloudStatus,
} from "../lib/api";
import { ToolCatalogPanel } from "../components/ToolCatalogPanel";

type Segment = "local" | "cloud";
type Tab = "discover" | "installed" | "roles" | "test";

interface RoleRow {
  key: string;
  name: string;
  icon: string;
  desc: string;
  current: string;
  compatible_tags: string[];
}

export function ModelHubPage() {
  const [segment, setSegment] = useState<Segment>("local");
  const [tab, setTab] = useState<Tab>("discover");
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("all");

  const [testModelId, setTestModelId] = useState("");
  const [testPrompt, setTestPrompt] = useState("Hello! Briefly introduce yourself in 2 sentences.");
  const [testRunning, setTestRunning] = useState(false);
  const [testOutput, setTestOutput] = useState("");
  const [testLatency, setTestLatency] = useState<number | null>(null);

  const [models, setModels] = useState<ModelInfo[]>([]);
  const [hw, setHw] = useState({ ram_gb: 0, ram_available_gb: 0, cpu_count: 0 });
  const [rolesList, setRolesList] = useState<RoleRow[]>([]);
  const [loadingModels, setLoadingModels] = useState(true);
  const [ollamaError, setOllamaError] = useState(false);
  const [cloudStatus, setCloudStatus] = useState<CloudStatus>({
    signed_in: false, ollama_reachable: false,
  });
  const [signinPending, setSigninPending] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [busyModel, setBusyModel] = useState<string>("");
  const [toast, setToast] = useState<{ kind: "ok" | "warn" | "err"; text: string } | null>(null);

  const showToast = useCallback((kind: "ok" | "warn" | "err", text: string) => {
    setToast({ kind, text });
    window.setTimeout(() => setToast(null), 4500);
  }, []);

  const fetchAll = useCallback(async (force = false) => {
    setLoadingModels(true);
    try {
      const [data, cs] = await Promise.all([
        getAvailableModels(),
        getCloudStatus(force),
      ]);
      if (data && data.models && data.models.length > 0) {
        setModels(data.models);
        if (data.role_defs && data.roles) {
          const mapped: RoleRow[] = Object.keys(data.role_defs).map((k) => ({
            key: k,
            name: data.role_defs[k].name,
            icon: data.role_defs[k].icon || "⚙️",
            desc: data.role_defs[k].description,
            current: data.roles[k] || "",
            compatible_tags: data.role_defs[k].compatible_tags || [],
          }));
          setRolesList(mapped);
        }
        if (data.hw) {
          setHw({
            ram_gb: data.hw.ram_gb || 0,
            ram_available_gb: data.hw.ram_available_gb || 0,
            cpu_count: data.hw.cpu_count || data.hw._count || 0,
          });
        }
        const installed = data.models.filter((m: any) => m.installed);
        if (installed.length > 0) {
          setTestModelId((prev) => prev || installed[0].id);
        }
        setOllamaError(false);
      } else {
        setOllamaError(true);
      }
      setCloudStatus(cs);
    } catch (e) {
      console.warn("Could not fetch models:", e);
      setOllamaError(true);
    } finally {
      setLoadingModels(false);
    }
  }, []);

  useEffect(() => { fetchAll(false); }, [fetchAll]);

  // Poll cloud status every 4s when a signin is pending — picks up the
  // moment Ollama finishes the browser flow.
  useEffect(() => {
    if (!signinPending) return;
    const id = window.setInterval(async () => {
      const cs = await getCloudStatus(true);
      setCloudStatus(cs);
      if (cs.signed_in) {
        setSigninPending(false);
        showToast("ok", "Ollama signed in. Cloud models are ready.");
        fetchAll(true);
      }
    }, 4000);
    return () => window.clearInterval(id);
  }, [signinPending, showToast, fetchAll]);

  // ── Filters ────────────────────────────────────────────────────────────

  const segmentedModels = useMemo(() => {
    return models.filter((m: any) => {
      const provider = m.provider || (m.id?.includes("-cloud") ? "ollama_cloud" : "local_ollama");
      if (segment === "local" && provider !== "local_ollama") return false;
      if (segment === "cloud" && provider !== "ollama_cloud" && provider !== "external_cloud" && provider !== "google_gemini") return false;
      return true;
    });
  }, [models, segment]);

  const filteredModels = segmentedModels.filter((m) => {
    if (search && !m.display_name.toLowerCase().includes(search.toLowerCase()) &&
        !m.family.toLowerCase().includes(search.toLowerCase())) return false;
    
    // Hide already installed models from the Discover tab (unless actively searching)
    if (tab === "discover" && m.installed && !search) return false;

    if (filter === "installed" && !m.installed) return false;
    if (filter === "code" && !m.purpose_tags.includes("code")) return false;
    if (filter === "chat" && !m.purpose_tags.includes("chat")) return false;
    if (filter === "vision" && !m.purpose_tags.includes("vision")) return false;
    return true;
  });

  const installedModels = useMemo(() => segmentedModels.filter((m) => m.installed), [segmentedModels]);

  // For the role dropdown we always offer both local installed AND cloud
  // models the user has pulled (installed), regardless of the current segment.
  const allUsableModels = useMemo(() => {
    return models.filter((m: any) => {
      const provider = m.provider || (m.id?.includes("-cloud") ? "ollama_cloud" : "local_ollama");
      if (!m.installed) return false;
      
      if (provider === "ollama_cloud") return cloudStatus.signed_in;
      return true;
    });
  }, [models, cloudStatus.signed_in]);

  // ── Actions ────────────────────────────────────────────────────────────

  const onInstall = async (id: string) => {
    setBusyModel(id);
    const r = await installModel(id);
    setBusyModel("");
    if (r.ok) {
      showToast("ok", `Started download for ${id}.`);
      window.setTimeout(() => fetchAll(false), 2000);
    } else {
      showToast("err", r.error || "Install failed.");
    }
  };

  const onDelete = async (id: string) => {
    if (!window.confirm(`Delete ${id}?`)) return;
    setBusyModel(id);
    const r = await deleteModel(id);
    setBusyModel("");
    if (r.ok) {
      showToast("ok", `Deleted ${id}.`);
      if (r.warning_roles && r.warning_roles.length > 0) {
        showToast("warn", `Cleared roles: ${r.warning_roles.join(", ")}`);
      }
      window.setTimeout(() => fetchAll(false), 1000);
    } else {
      showToast("err", r.error || "Delete failed.");
    }
  };

  const onAssignRole = async (role: string, modelId: string) => {
    const r = await assignModelRole(role, modelId);
    if (r.ok) {
      const warning = r.data?.warning;
      if (warning) showToast("warn", warning);
      else showToast("ok", `Assigned ${modelId || "(none)"} to ${role}.`);
      fetchAll(false);
    } else {
      showToast("err", r.error || "Assignment failed.");
    }
  };

  const onRestoreDefaults = async () => {
    const r = await restoreModelDefaults();
    if (r.ok) {
      showToast("ok", "Restored recommended defaults.");
      fetchAll(false);
    } else {
      showToast("err", r.error || "Restore failed.");
    }
  };

  const onRefresh = async () => {
    setRefreshing(true);
    // Always refresh both segments so the user never has to think about
    // which one they're on. Cloud refresh hits ollama.com/search?c=cloud
    // and rebuilds the cloud registry; library refresh hits /library.
    const [libRes, cloudRes] = await Promise.all([
      refreshModelLibrary(true),
      refreshCloudModels(true),
    ]);
    await fetchAll(true);
    setRefreshing(false);
    const liveCount = cloudRes.data?.live_count ?? cloudRes.data?.count ?? 0;
    if (liveCount > 0) {
      showToast("ok", `Refreshed · ${liveCount} cloud models, ${libRes.data?.count ?? 0} library models.`);
    } else if (cloudRes.data?.error) {
      showToast("warn", `Cloud fetch failed (${cloudRes.data.error}). Showing cached/static list.`);
    } else {
      showToast("ok", "Refreshed.");
    }
  };

  const onOllamaSignIn = async () => {
    const r = await ollamaSignIn();
    const data: any = r as any;
    if (!r.ok) {
      showToast("err", r.error || "Sign-in failed.");
      return;
    }
    // The bridge tells us which of the four cases we hit.
    switch (data.state) {
      case "already_signed_in":
        showToast("ok", `Already signed in as ${data.user || "Ollama user"}.`);
        fetchAll(true);
        return;
      case "browser_required":
        // CLI emitted a URL — open it ourselves; the user's browser is
        // reachable from the renderer even when the bridge's xdg-open
        // path is not.
        if (data.auth_url) {
          window.open(data.auth_url, "_blank", "noopener,noreferrer");
        }
        setSigninPending(true);
        showToast("ok", "Browser opened — complete sign-in there.");
        return;
      case "browser_opened":
        setSigninPending(true);
        showToast("ok", "Ollama is opening your browser. Complete sign-in there.");
        return;
      case "completed":
        showToast("ok", "Signed in.");
        fetchAll(true);
        return;
      default:
        showToast("ok", r.message || "Signin completed.");
        fetchAll(true);
    }
  };

  const runTest = async () => {
    if (!testModelId) return;
    setTestRunning(true);
    setTestOutput("");
    setTestLatency(null);
    const r = await testModel(testModelId, testPrompt);
    setTestRunning(false);
    if (r.ok) {
      setTestOutput(r.output || "(no output)");
      if (typeof r.latency_ms === "number") setTestLatency(r.latency_ms);
    } else {
      setTestOutput(`Error: ${r.error || "model failed"}`);
    }
  };

  // ── Render ─────────────────────────────────────────────────────────────

  const totalLocal = useMemo(() => models.filter((m: any) => (m.provider || "local_ollama") === "local_ollama").length, [models]);
  const totalCloud = useMemo(() => models.filter((m: any) => m.provider === "ollama_cloud").length, [models]);
  const installedLocal = useMemo(() => models.filter((m: any) => m.installed && (m.provider || "local_ollama") === "local_ollama").length, [models]);

  return (
    <div style={{ padding: "32px", display: "flex", flexDirection: "column", height: "100%", overflowY: "auto" }}>
      {/* Header */}
      <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", marginBottom: 24 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
          <Database size={32} color="var(--color-accent-primary)" />
          <div>
            <h1 style={{ fontSize: 28, fontWeight: 800, margin: 0, letterSpacing: 1.5, color: "var(--color-text-primary)", textTransform: "uppercase" }}>MODEL HUB</h1>
            <div style={{ fontSize: 13, color: "var(--color-text-muted)", marginTop: 6, letterSpacing: 0.5 }}>Local + cloud models · cognitive role assignments</div>
          </div>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          {!cloudStatus.signed_in && (
            <button
              onClick={onOllamaSignIn}
              disabled={signinPending}
              style={{
                display: "flex", alignItems: "center", gap: 6,
                padding: "8px 16px", borderRadius: 20,
                background: "linear-gradient(135deg, #facc15, #f97316)",
                color: "#0a0f19", border: "none", fontWeight: 700, fontSize: 12,
                cursor: signinPending ? "default" : "pointer",
              }}
            >
              <LogIn size={14} /> {signinPending ? "Waiting…" : "Sign into Ollama"}
            </button>
          )}
          <button onClick={onRefresh} disabled={refreshing} style={pillBtnStyle(refreshing)}>
            <RotateCw size={14} className={refreshing ? "spin" : ""} /> {refreshing ? "Refreshing…" : "Refresh"}
          </button>
        </div>
      </div>

      {/* Local / Cloud segmented control */}
      <div role="tablist" aria-label="Model source" style={{
        display: "inline-flex",
        background: "var(--color-bg-elevated)",
        border: "1px solid var(--color-border-subtle)",
        borderRadius: 999,
        padding: 4,
        marginBottom: 24,
        alignSelf: "flex-start",
        cursor: "pointer",
      }}>
        <SegmentBtn active={segment === "local"} onClick={() => setSegment("local")} icon={<HardDrive size={14} />} label="Local" badge={installedLocal > 0 ? `${installedLocal}/${totalLocal}` : `${totalLocal}`} />
        <SegmentBtn active={segment === "cloud"} onClick={() => setSegment("cloud")} icon={<Cloud size={14} />} label="Cloud" badge={`${totalCloud}`} />
      </div>

      {/* Telemetry / status banner — switches face based on segment */}
      {segment === "local" ? (
        <TelemetryBanner
          loading={loadingModels} ollamaError={ollamaError} hw={hw}
          installedCount={installedLocal} totalCount={totalLocal}
        />
      ) : (
        <CloudBanner
          status={cloudStatus} signinPending={signinPending}
          onSignIn={onOllamaSignIn}
        />
      )}

      {/* Tabs */}
      <div style={{ display: "flex", gap: 8, marginBottom: 24, borderBottom: "1px solid var(--color-border-subtle)", paddingBottom: 16 }}>
        {([
          { id: "discover", label: "Discover", icon: <Search size={14} /> },
          { id: "installed", label: segment === "cloud" ? "Available" : "Installed", icon: <Box size={14} /> },
          { id: "roles", label: "Roles", icon: <Settings size={14} /> },
          { id: "test", label: "Test", icon: <Play size={14} /> },
        ] as { id: Tab; label: string; icon: React.ReactNode }[]).map((t) => (
          <button
            key={t.id}
            onClick={() => setTab(t.id)}
            style={{
              display: "flex", alignItems: "center", gap: 8,
              padding: "8px 16px", borderRadius: 20,
              cursor: "pointer", border: "none",
              background: tab === t.id ? "var(--color-text-primary)" : "transparent",
              color: tab === t.id ? "var(--color-bg-base)" : "var(--color-text-muted)",
              fontWeight: tab === t.id ? 700 : 500,
              fontSize: 12, transition: "all 0.2s",
            }}
          >
            {t.icon} {t.label}
          </button>
        ))}
      </div>

      <AnimatePresence mode="wait">
        <motion.div
          key={`${segment}-${tab}`}
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -10 }}
          transition={{ duration: 0.2 }}
          style={{ flex: 1, display: "flex", flexDirection: "column", gap: 24 }}
        >
          {/* DISCOVER TAB */}
          {tab === "discover" && (
            <>
              <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
                <div style={{ flex: 1, position: "relative", minWidth: 240 }}>
                  <Search size={16} style={{ position: "absolute", left: 16, top: 12, color: "var(--color-text-muted)" }} />
                  <input
                    type="text" placeholder="Search models..."
                    value={search} onChange={(e) => setSearch(e.target.value)}
                    style={{ width: "100%", padding: "10px 16px 10px 40px", borderRadius: 24, border: "1px solid var(--color-border-subtle)", background: "var(--color-bg-surface)", color: "white", outline: "none" }}
                  />
                </div>
                {(["all", "installed", "code", "chat", "vision"] as const).map((f) => (
                  <button
                    key={f}
                    onClick={() => setFilter(f)}
                    style={{
                      padding: "0 16px", borderRadius: 20, border: "none",
                      cursor: "pointer", fontSize: 11, fontWeight: 600, textTransform: "capitalize",
                      background: filter === f ? "rgba(45,110,255,0.2)" : "rgba(255,255,255,0.05)",
                      color: filter === f ? "white" : "var(--color-text-muted)",
                    }}
                  >
                    {f}
                  </button>
                ))}
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr", gap: 16, maxWidth: 900 }}>
                {ollamaError && segment === "local" ? (
                  <div className="empty-state" style={{ marginTop: 24 }}>
                    <div className="empty-state-icon">❌</div>
                    <div className="empty-state-title">Ollama is unreachable</div>
                    <div className="empty-state-text">Cannot load local models. Please ensure the Ollama service is running.</div>
                  </div>
                ) : filteredModels.length === 0 ? (
                  <div className="empty-state" style={{ marginTop: 24 }}>
                    <div className="empty-state-icon">∅</div>
                    <div className="empty-state-title">No models match</div>
                    <div className="empty-state-text">{segment === "cloud" ? "No cloud models in this filter." : "Try changing the filter or search."}</div>
                  </div>
                ) : (
                  filteredModels.map((m) => (
                    <ModelCard
                      key={m.id} model={m}
                      onInstall={onInstall}
                      onDelete={onDelete}
                      onTest={(id) => { setTab("test"); setTestModelId(id); }}
                      onAssign={() => setTab("roles")}
                    />
                  ))
                )}
              </div>
            </>
          )}

          {/* INSTALLED / AVAILABLE TAB */}
          {tab === "installed" && (
            <div style={{ display: "grid", gridTemplateColumns: "1fr", gap: 16, maxWidth: 800 }}>
              {segment === "cloud" && !cloudStatus.signed_in && (
                <div style={cardWarnStyle}>
                  <AlertTriangle size={16} /> Sign in to Ollama to enable cloud models.
                </div>
              )}
              {(segment === "local" ? installedModels : segmentedModels).length === 0 ? (
                <div className="empty-state">
                  <div className="empty-state-title">{segment === "local" ? "No models installed yet" : "No cloud models available"}</div>
                  <div className="empty-state-text">{segment === "local" ? "Browse the Discover tab to install one." : "Check back later — new cloud models appear here."}</div>
                </div>
              ) : (
                (segment === "local" ? installedModels : segmentedModels).map((m) => (
                  <ModelCard
                    key={m.id} model={m} installedView
                    onTest={(id) => { setTab("test"); setTestModelId(id); }}
                    onDelete={onDelete}
                    onAssign={() => setTab("roles")}
                  />
                ))
              )}
            </div>
          )}

          {/* ROLES TAB */}
          {tab === "roles" && (
            <div style={{ maxWidth: 900 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 24 }}>
                <p style={{ color: "var(--color-text-muted)", fontSize: 13, margin: 0 }}>
                  Configure which model powers each Anion cognitive capability. Local + cloud are both eligible — Aria UI uses your <strong>Primary Assistant</strong>.
                </p>
                <button onClick={onRestoreDefaults} style={pillBtnStyle(false)}>
                  <RotateCw size={14} /> Restore Defaults
                </button>
              </div>

              <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
                {rolesList.map((role) => {
                  const currentModel = models.find((m) => m.id === role.current);
                  const currentProvider = (currentModel as any)?.provider || (role.current?.includes("-cloud") ? "ollama_cloud" : "");
                  const localOptions = allUsableModels.filter((m: any) => (m.provider || "local_ollama") === "local_ollama");
                  const cloudOptions = allUsableModels.filter((m: any) => m.provider === "ollama_cloud");
                  const googleGeminiOptions = allUsableModels.filter((m: any) => m.provider === "google_gemini");

                  return (
                    <div key={role.key} style={{ padding: 20, background: "var(--color-bg-elevated)", border: `1px solid ${!role.current ? "rgba(255,165,0,0.3)" : "var(--color-border-subtle)"}`, borderRadius: 16 }}>
                      <div style={{ display: "flex", gap: 16 }}>
                        <div style={{ display: "flex", alignItems: "center", justifyContent: "center", width: 36, height: 36, borderRadius: "50%", background: "var(--color-bg-base)", border: "1px solid var(--color-border-subtle)", flexShrink: 0, fontSize: 16 }}>
                          {role.icon}
                        </div>
                        <div style={{ flex: 1 }}>
                          <div style={{ fontSize: 14, fontWeight: 700, color: "var(--color-text-primary)", marginBottom: 4 }}>
                            {role.name}
                            {currentProvider && (
                              <span style={providerBadgeStyle(currentProvider)}>
                                {["ollama_cloud", "ollama_free_api", "google_gemini"].includes(currentProvider) ? <Cloud size={10} /> : <HardDrive size={10} />}
                                {["ollama_cloud", "ollama_free_api", "google_gemini"].includes(currentProvider) ? "Cloud" : "Local"}
                              </span>
                            )}
                          </div>
                          <div style={{ fontSize: 12, color: "var(--color-text-secondary)", marginBottom: 16 }}>{role.desc}</div>

                          <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                            <div style={{ position: "relative" }}>
                              <select
                                value={role.current}
                                onChange={(e) => onAssignRole(role.key, e.target.value)}
                                style={{
                                  padding: "8px 36px 8px 12px", borderRadius: 8,
                                  background: "var(--color-bg-base)",
                                  border: "1px solid var(--color-border-subtle)",
                                  color: "var(--color-text-primary)",
                                  outline: "none", fontSize: 13, fontWeight: 500,
                                  minWidth: 280, appearance: "none", cursor: "pointer",
                                }}
                              >
                                <option value="">{role.key === "vision" ? "— Turn Off Vision Feature —" : "— No model assigned —"}</option>
                                {localOptions.length > 0 && (
                                  <optgroup label="🖥  Local (installed)">
                                    {localOptions.map((m: any) => (
                                      <option key={m.id} value={m.id}>{m.display_name}</option>
                                    ))}
                                  </optgroup>
                                )}
                                {cloudOptions.length > 0 && (
                                  <optgroup label="☁  Ollama Cloud">
                                    {cloudOptions.map((m: any) => (
                                      <option key={m.id} value={m.id}>{m.display_name}</option>
                                    ))}
                                  </optgroup>
                                )}

                                {googleGeminiOptions.length > 0 && (
                                  <optgroup label="⚡  Google Gemini API">
                                    {googleGeminiOptions.map((m: any) => (
                                      <option key={m.id} value={m.id}>{m.display_name}</option>
                                    ))}
                                  </optgroup>
                                )}
                              </select>
                              <div style={{ position: "absolute", right: 12, top: "50%", transform: "translateY(-50%)", pointerEvents: "none", color: "var(--color-text-muted)", display: "flex", alignItems: "center" }}>
                                <ChevronDown size={14} />
                              </div>
                            </div>

                            {role.current && (
                              <button
                                onClick={() => onAssignRole(role.key, "")}
                                style={{ padding: "6px 12px", borderRadius: 8, border: "1px solid var(--color-border-subtle)", background: "transparent", color: "var(--color-text-muted)", fontSize: 11, cursor: "pointer" }}
                              >Clear</button>
                            )}

                            {!role.current && (
                              <span style={{ fontSize: 11, color: "var(--color-status-warning)" }}>⚠️ Unassigned</span>
                            )}
                          </div>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* TEST TAB */}
          {tab === "test" && (
            <div style={{ maxWidth: 800, display: "flex", flexDirection: "column", gap: 24 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 16, flexWrap: "wrap" }}>
                <span style={{ fontSize: 13, color: "var(--color-text-secondary)", fontWeight: 600 }}>Model:</span>
                <select
                  value={testModelId} onChange={(e) => setTestModelId(e.target.value)}
                  style={{ padding: "8px 16px", borderRadius: 8, background: "var(--color-bg-surface)", border: "1px solid var(--color-border-subtle)", color: "white", outline: "none", fontSize: 13, minWidth: 280 }}
                >
                  <option value="">— Pick a model —</option>
                  {/* Test tab only lists models that are actually pulled
                      into the local Ollama daemon (visible in
                      `ollama list`). Cloud models that haven't been
                      pulled yet show up under Discover with an Install
                      button instead. */}
                  {(() => {
                    const installed = models.filter((m: any) => m.installed);
                    const local = installed.filter((m: any) => (m.provider || "local_ollama") === "local_ollama");
                    const cloud = installed.filter((m: any) => m.provider === "ollama_cloud");
                    const freeApi = installed.filter((m: any) => m.provider === "ollama_free_api");
                    return (
                      <>
                        {local.length > 0 && (
                          <optgroup label="🖥  Local (installed)">
                            {local.map((m: any) => (
                              <option key={m.id} value={m.id}>{m.display_name}</option>
                            ))}
                          </optgroup>
                        )}
                        {cloud.length > 0 && (
                          <optgroup label="☁  Ollama Cloud (pulled)">
                            {cloud.map((m: any) => (
                              <option key={m.id} value={m.id}>{m.display_name}</option>
                            ))}
                          </optgroup>
                        )}
                        {freeApi.length > 0 && (
                          <optgroup label="🌐  Ollama Free API">
                            {freeApi.map((m: any) => (
                              <option key={m.id} value={m.id}>{m.display_name}</option>
                            ))}
                          </optgroup>
                        )}
                        {local.length === 0 && cloud.length === 0 && freeApi.length === 0 && (
                          <option value="" disabled>
                            No models pulled — install one first.
                          </option>
                        )}
                      </>
                    );
                  })()}
                </select>
              </div>

              <div>
                <textarea
                  value={testPrompt} onChange={(e) => setTestPrompt(e.target.value)}
                  placeholder="Enter a prompt to test this model..."
                  style={{ width: "100%", height: 120, padding: 16, borderRadius: 16, background: "var(--color-bg-surface)", border: "1px solid var(--color-border-subtle)", color: "white", outline: "none", resize: "none", fontFamily: "var(--font-mono)", fontSize: 12 }}
                />
                <div style={{ display: "flex", gap: 8, marginTop: 12, flexWrap: "wrap" }}>
                  {["Summarize this", "Write a python script", "Analyze code", "Explain quickly"].map((p) => (
                    <button key={p} onClick={() => setTestPrompt(p)} style={{ padding: "4px 12px", borderRadius: 12, background: "rgba(255,255,255,0.05)", border: "none", color: "var(--color-text-muted)", fontSize: 10, cursor: "pointer" }}>{p}</button>
                  ))}
                </div>
              </div>

              <div>
                <motion.button
                  whileHover={{ opacity: 0.9 }} whileTap={{ scale: 0.98 }}
                  onClick={runTest} disabled={testRunning || !testModelId}
                  style={{ display: "flex", alignItems: "center", gap: 8, padding: "10px 24px", borderRadius: 24, background: testRunning || !testModelId ? "var(--color-text-muted)" : "var(--color-status-healthy)", color: "var(--color-bg-base)", border: "none", fontWeight: 700, fontSize: 12, cursor: testRunning || !testModelId ? "default" : "pointer" }}
                >
                  {testRunning ? <RotateCw size={14} className="spin" /> : <Play size={14} fill="currentColor" />}
                  {testRunning ? "Running…" : "Run Test"}
                </motion.button>
              </div>

              {(testOutput || testRunning) && (
                <div style={{ padding: 20, borderRadius: 16, background: "var(--color-bg-elevated)", border: "1px solid var(--color-border-subtle)", minHeight: 150 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
                    <div style={{ fontSize: 10, fontWeight: 700, color: "var(--color-accent-memory)", letterSpacing: 1 }}>OUTPUT</div>
                    {testLatency !== null && <div style={{ fontSize: 10, color: "var(--color-text-muted)" }}>{testLatency} ms</div>}
                  </div>
                  {testRunning && !testOutput ? (
                    <div style={{ color: "var(--color-text-muted)", fontSize: 12, fontStyle: "italic", display: "flex", alignItems: "center", gap: 8 }}><RotateCw size={12} className="spin" /> Thinking…</div>
                  ) : (
                    <div style={{ fontSize: 13, color: "var(--color-text-primary)", lineHeight: 1.6, fontFamily: "var(--font-mono)", whiteSpace: "pre-wrap" }}>
                      {testOutput}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </motion.div>
      </AnimatePresence>

      <div style={{ marginTop: 24, padding: "0 24px 24px" }}>
        <ToolCatalogPanel />
      </div>

      {/* Toast */}
      <AnimatePresence>
        {toast && (
          <motion.div
            key="toast"
            initial={{ opacity: 0, y: 24 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 24 }}
            style={{
              position: "fixed", bottom: 24, right: 24, zIndex: 60,
              padding: "12px 20px", borderRadius: 12,
              background: toast.kind === "ok" ? "rgba(34,197,94,0.15)" : toast.kind === "warn" ? "rgba(234,179,8,0.15)" : "rgba(239,68,68,0.15)",
              border: `1px solid ${toast.kind === "ok" ? "rgba(34,197,94,0.4)" : toast.kind === "warn" ? "rgba(234,179,8,0.4)" : "rgba(239,68,68,0.4)"}`,
              color: "var(--color-text-primary)",
              fontSize: 13, maxWidth: 420, boxShadow: "0 12px 40px rgba(0,0,0,0.4)",
            }}
          >
            {toast.text}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

// ── Helpers ──────────────────────────────────────────────────────────────

const pillBtnStyle = (busy: boolean): React.CSSProperties => ({
  display: "flex", alignItems: "center", gap: 6,
  padding: "8px 16px",
  background: busy ? "rgba(168,85,247,0.08)" : "rgba(168,85,247,0.15)",
  borderRadius: 20, color: "#c084fc", border: "none",
  fontSize: 12, fontWeight: 700, cursor: busy ? "default" : "pointer",
});

const providerBadgeStyle = (provider: string): React.CSSProperties => {
  const isCloud = ["ollama_cloud", "google_gemini"].includes(provider);
  return {
    display: "inline-flex", alignItems: "center", gap: 4,
    marginLeft: 8, padding: "2px 8px", borderRadius: 10,
    fontSize: 9, fontWeight: 700, textTransform: "uppercase",
    background: isCloud ? "rgba(56,189,248,0.15)" : "rgba(34,197,94,0.15)",
    color: isCloud ? "#38bdf8" : "#22c55e",
  };
};

const cardWarnStyle: React.CSSProperties = {
  display: "flex", alignItems: "center", gap: 8,
  padding: "12px 16px", borderRadius: 12,
  background: "rgba(234,179,8,0.1)",
  border: "1px solid rgba(234,179,8,0.3)",
  color: "#fde68a", fontSize: 13,
};

function SegmentBtn({ active, onClick, icon, label, badge }: { active: boolean; onClick: () => void; icon: React.ReactNode; label: string; badge?: string }) {
  return (
    <button
      onClick={onClick}
      role="tab"
      aria-selected={active}
      style={{
        display: "flex", alignItems: "center", gap: 8,
        padding: "8px 18px", borderRadius: 999, border: "none", cursor: "pointer",
        background: active ? "var(--color-accent-primary)" : "transparent",
        color: active ? "var(--color-bg-base)" : "var(--color-text-secondary)",
        fontWeight: 700, fontSize: 13, transition: "all 0.18s ease",
      }}
    >
      {icon} {label}
      {badge && (
        <span style={{
          fontSize: 10, padding: "2px 8px", borderRadius: 10,
          background: active ? "rgba(0,0,0,0.18)" : "rgba(255,255,255,0.06)",
          color: active ? "var(--color-bg-base)" : "var(--color-text-muted)",
          fontWeight: 600,
        }}>{badge}</span>
      )}
    </button>
  );
}

function TelemetryBanner({ loading, ollamaError, hw, installedCount, totalCount }: { loading: boolean; ollamaError: boolean; hw: { ram_gb: number; ram_available_gb: number; cpu_count: number }; installedCount: number; totalCount: number }) {
  return (
    <div style={{
      background: "linear-gradient(135deg, rgba(45,110,255,0.08) 0%, rgba(168,85,247,0.04) 100%)",
      border: "1px solid rgba(45,110,255,0.15)",
      borderRadius: 16, padding: "20px 28px", marginBottom: 24,
      display: "flex", alignItems: "center", justifyContent: "space-between",
    }}>
      <div style={{ display: "flex", flexDirection: "column", gap: 8, flex: 1 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, color: "var(--color-accent-primary)", fontWeight: 800, letterSpacing: 1.5, textTransform: "uppercase" }}>
          <Activity size={14} /> System Telemetry
        </div>
        <div style={{ fontSize: 22, color: "white", fontFamily: "var(--font-mono)", letterSpacing: -0.5, display: "flex", alignItems: "center", gap: 12 }}>
          <span>{hw.ram_gb}GB <span style={{ color: "var(--color-text-muted)", fontSize: 14 }}>RAM</span></span>
          <span style={{ opacity: 0.3 }}>|</span>
          <span>{hw.ram_available_gb.toFixed(1)}GB <span style={{ color: "var(--color-text-muted)", fontSize: 14 }}>Free</span></span>
          <span style={{ opacity: 0.3 }}>|</span>
          <span>{hw.cpu_count} <span style={{ color: "var(--color-text-muted)", fontSize: 14 }}>Cores</span></span>
        </div>
        <div style={{ fontSize: 12, color: "var(--color-text-secondary)" }}>
          {loading ? "Loading model catalog…" :
            ollamaError ? <span style={{ color: "var(--color-status-error)" }}>Ollama unreachable.</span> :
            <><span style={{ color: "var(--color-status-healthy)", fontWeight: 700 }}>{installedCount}</span> of {totalCount} local models installed.</>}
        </div>
      </div>
      <Cpu size={36} color="var(--color-accent-primary)" strokeWidth={1.5} />
    </div>
  );
}

function CloudBanner({ status, signinPending, onSignIn }: { status: CloudStatus; signinPending: boolean; onSignIn: () => void }) {
  const signedIn = status.signed_in;
  return (
    <div style={{
      background: signedIn
        ? "linear-gradient(135deg, rgba(56,189,248,0.08) 0%, rgba(34,197,94,0.04) 100%)"
        : "linear-gradient(135deg, rgba(234,179,8,0.08) 0%, rgba(168,85,247,0.04) 100%)",
      border: `1px solid ${signedIn ? "rgba(56,189,248,0.2)" : "rgba(234,179,8,0.2)"}`,
      borderRadius: 16, padding: "20px 28px", marginBottom: 24,
      display: "flex", alignItems: "center", justifyContent: "space-between", gap: 16,
    }}>
      <div style={{ display: "flex", flexDirection: "column", gap: 8, flex: 1 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, color: signedIn ? "#38bdf8" : "#facc15", fontWeight: 800, letterSpacing: 1.5, textTransform: "uppercase" }}>
          <Cloud size={14} /> Ollama Cloud
        </div>
        <div style={{ fontSize: 18, color: "white", fontWeight: 600 }}>
          {signedIn ? <>Signed in {status.user ? `as ${status.user}` : ""}.</> : "Not signed in."}
        </div>
        <div style={{ fontSize: 12, color: "var(--color-text-secondary)" }}>
          {signedIn
            ? "Cloud models are ready — assign them to roles like any local model."
            : "Cloud models like gemma4:31b-cloud need an Ollama account. Sign in once, all cloud models become available."}
        </div>
      </div>
      {!signedIn && (
        <button
          onClick={onSignIn} disabled={signinPending}
          style={{
            display: "flex", alignItems: "center", gap: 8,
            padding: "12px 20px", borderRadius: 24,
            background: signinPending ? "rgba(234,179,8,0.2)" : "linear-gradient(135deg, #facc15, #f97316)",
            color: signinPending ? "#facc15" : "#0a0f19",
            border: "none", fontWeight: 700, fontSize: 13,
            cursor: signinPending ? "default" : "pointer",
            boxShadow: signinPending ? "none" : "0 8px 24px rgba(249,115,22,0.3)",
          }}
        >
          <LogIn size={14} /> {signinPending ? "Waiting for browser…" : "Sign in to Ollama"}
        </button>
      )}
    </div>
  );
}
