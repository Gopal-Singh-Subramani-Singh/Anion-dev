import React, { useEffect, useState, useRef } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Eye, X } from "lucide-react";
import { getSystemAwareness } from "../lib/api";
import { usePolling } from "../hooks/usePolling";

export function AwarenessToast() {
  const [bulletin, setBulletin] = useState<string>("");
  const [visible, setVisible] = useState(false);
  const lastBulletin = useRef<string>("");

  usePolling(async () => {
    try {
      const data = await getSystemAwareness();
      if (!data) return;
      
      const newBull = data.situation_bulletin;
      // Only pop a toast if the vision bulletin changes and isn't just the default
      if (newBull && newBull !== lastBulletin.current && newBull !== "System state normal.") {
        lastBulletin.current = newBull;
        
        // Silence "Vision offline" toasts if there's an API error or it's disabled
        if (!newBull.startsWith("[Vision") && !newBull.includes("Vision offline")) {
          setBulletin(newBull);
          setVisible(true);
        }
      }
    } catch (e) {
      // ignore network errors
    }
  }, 30000); // Check every 30 seconds to not overwhelm the vision LLM

  // Auto-dismiss after 6 seconds
  useEffect(() => {
    if (visible) {
      const t = window.setTimeout(() => setVisible(false), 8000);
      return () => clearTimeout(t);
    }
  }, [visible, bulletin]);

  return (
    <div
      style={{
        position: "fixed",
        right: 24,
        bottom: 24,
        zIndex: 9999,
        pointerEvents: "none",
        display: "flex",
        flexDirection: "column",
        gap: 12,
      }}
    >
      <AnimatePresence>
        {visible && bulletin && (
          <motion.div
            initial={{ opacity: 0, y: 10, scale: 0.95 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 10, scale: 0.95, transition: { duration: 0.2 } }}
            style={{
              pointerEvents: "auto",
              minWidth: 280,
              maxWidth: 380,
              padding: "12px 16px",
              borderRadius: "var(--radius-lg)",
              background: "var(--color-bg-overlay)",
              backdropFilter: "blur(20px)",
              WebkitBackdropFilter: "blur(20px)",
              border: "1px solid var(--color-border-strong)",
              boxShadow: "var(--shadow-overlay)",
              color: "var(--color-text-primary)",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 4 }}>
              <Eye size={14} color="var(--color-accent-primary)" />
              <span style={{ fontWeight: 600, fontSize: "var(--text-sm)" }}>
                Awareness Update
              </span>
              <div style={{ flex: 1 }} />
              <button
                type="button"
                onClick={() => setVisible(false)}
                style={{
                  background: "transparent",
                  border: "none",
                  color: "var(--color-text-muted)",
                  cursor: "pointer",
                  padding: 2,
                }}
              >
                <X size={14} />
              </button>
            </div>
            <div style={{ fontSize: "var(--text-sm)", color: "var(--color-text-secondary)", lineHeight: 1.4 }}>
              <span style={{ color: "var(--color-text-primary)", fontWeight: 500 }}>Vision Insight:</span>
              <div style={{ marginTop: 4, opacity: 0.9 }}>
                {bulletin.replace(/^\[Vision API Error\][\s\S]*/, "Vision offline.")}
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
