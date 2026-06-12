import React, { useState, useEffect } from "react";
import { motion } from "framer-motion";
import { Activity, Star, Settings, LayoutGrid, Bookmark, X } from "lucide-react";
import "../styles/tokens.css";
import { API_BASE } from "../lib/api";

// Companion-namespaced endpoints under the central API base
const COMPANION_API = `${API_BASE}/api/companion`;

export function SmartHubPage() {
  const [hubState, setHubState] = useState<any>(null);
  const [loading, setLoading] = useState(true);

  const fetchHub = async () => {
    try {
      const res = await fetch(`${COMPANION_API}/smart_hub`);
      const json = await res.json();
      if (json.ok) {
        setHubState(json.data);
      }
    } catch (err) {
      console.error(err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchHub();
    const interval = setInterval(fetchHub, 60000); // refresh every minute
    return () => clearInterval(interval);
  }, []);

  const handleAction = async (itemId: string, action: "save" | "dismiss" | "open") => {
    try {
      await fetch(`${COMPANION_API}/smart_hub/interact`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ item_id: itemId, action })
      });
      fetchHub();
    } catch (err) {
      console.error(err);
    }
  };

  if (loading) {
    return (
      <div style={{ padding: 40, display: "flex", justifyContent: "center" }}>
        <div className="animate-pulse" style={{ color: "var(--color-text-muted)" }}>Loading Smart Hub...</div>
      </div>
    );
  }

  if (!hubState || !hubState.sections) {
    return (
      <div style={{ padding: 40, color: "var(--color-text-muted)" }}>
        Smart Hub is offline or currently unavailable.
      </div>
    );
  }

  const { sections, interests } = hubState;

  return (
    <div style={{ height: "100%", overflowY: "auto", padding: "32px 40px", backgroundColor: "var(--color-bg-base)" }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 32 }}>
        <div>
          <h1 style={{ fontSize: 24, fontWeight: 600, margin: 0, color: "var(--color-text-primary)" }}>Smart Hub</h1>
          <p style={{ margin: "4px 0 0", color: "var(--color-text-muted)", fontSize: 13 }}>
            Personalized feed based on your active threads and goals.
          </p>
        </div>
      </div>

      {/* For You Section */}
      {sections.for_you && sections.for_you.length > 0 && (
        <div style={{ marginBottom: 40 }}>
          <h2 style={{ fontSize: 16, fontWeight: 600, color: "var(--color-text-primary)", marginBottom: 16, display: "flex", alignItems: "center", gap: 8 }}>
            <Star size={16} color="var(--color-accent-primary)" /> For You
          </h2>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))", gap: 16 }}>
            {sections.for_you.map((item: any) => (
              <HubCard key={item.id} item={item} onAction={handleAction} />
            ))}
          </div>
        </div>
      )}

      {/* Local AI Section */}
      {sections.local_ai && sections.local_ai.length > 0 && (
        <div style={{ marginBottom: 40 }}>
          <h2 style={{ fontSize: 16, fontWeight: 600, color: "var(--color-text-primary)", marginBottom: 16, display: "flex", alignItems: "center", gap: 8 }}>
            <Activity size={16} color="#34d399" /> Local AI & Models
          </h2>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))", gap: 16 }}>
            {sections.local_ai.map((item: any) => (
              <HubCard key={item.id} item={item} onAction={handleAction} />
            ))}
          </div>
        </div>
      )}

      {/* Linux Section */}
      {sections.linux && sections.linux.length > 0 && (
        <div style={{ marginBottom: 40 }}>
          <h2 style={{ fontSize: 16, fontWeight: 600, color: "var(--color-text-primary)", marginBottom: 16, display: "flex", alignItems: "center", gap: 8 }}>
            <LayoutGrid size={16} color="#fbbf24" /> Linux & Systems
          </h2>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))", gap: 16 }}>
            {sections.linux.map((item: any) => (
              <HubCard key={item.id} item={item} onAction={handleAction} />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function HubCard({ item, onAction }: { item: any, onAction: (id: string, action: any) => void }) {
  return (
    <motion.div 
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      style={{
        backgroundColor: "var(--color-bg-card)",
        border: "1px solid var(--color-border-card)",
        borderRadius: "var(--radius-lg)",
        padding: 16,
        display: "flex",
        flexDirection: "column",
        gap: 12
      }}
    >
      <div style={{ fontSize: 11, color: "var(--color-text-muted)", display: "flex", justifyContent: "space-between" }}>
        <span>{item.source}</span>
        <span>{item.freshness}</span>
      </div>
      
      <h3 style={{ fontSize: 14, fontWeight: 500, margin: 0, color: "var(--color-text-primary)", lineHeight: 1.4 }}>
        <a 
          href={item.url} 
          target="_blank" 
          rel="noreferrer" 
          onClick={() => onAction(item.id, "open")}
          style={{ color: "inherit", textDecoration: "none" }}
        >
          {item.title}
        </a>
      </h3>
      
      <p style={{ fontSize: 12, color: "var(--color-text-secondary)", margin: 0, lineHeight: 1.5, flex: 1, overflow: "hidden", textOverflow: "ellipsis", display: "-webkit-box", WebkitLineClamp: 3, WebkitBoxOrient: "vertical" }}>
        {item.summary}
      </p>

      {item.why_relevant && item.why_relevant.length > 0 && (
        <div style={{ fontSize: 10, color: "var(--color-accent-primary)", backgroundColor: "var(--color-accent-subtle)", padding: "4px 8px", borderRadius: 4, display: "inline-block", alignSelf: "flex-start" }}>
          {item.why_relevant[0]}
        </div>
      )}

      <div style={{ display: "flex", gap: 8, marginTop: 4, borderTop: "1px solid var(--color-border-subtle)", paddingTop: 12 }}>
        <button 
          onClick={() => onAction(item.id, "save")}
          style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 11, color: "var(--color-text-muted)", background: "transparent", border: "none", cursor: "pointer", padding: "4px 8px", borderRadius: 4 }}
        >
          <Bookmark size={12} /> Save
        </button>
        <button 
          onClick={() => onAction(item.id, "dismiss")}
          style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 11, color: "var(--color-text-muted)", background: "transparent", border: "none", cursor: "pointer", padding: "4px 8px", borderRadius: 4 }}
        >
          <X size={12} /> Dismiss
        </button>
      </div>
    </motion.div>
  );
}
