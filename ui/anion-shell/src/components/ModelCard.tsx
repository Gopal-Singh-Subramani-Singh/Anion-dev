import React, { useState } from "react";
import { motion } from "framer-motion";
import { Download, Trash2, Settings, Play, CheckCircle2, Cloud, LogIn } from "lucide-react";

export interface ModelInfo {
  id: string;
  display_name: string;
  short_description: string;
  family: string;
  parameter_size: string;
  category: string;
  use_case_label: string;
  hw_recommendation: string;
  installed: boolean;
  /** True when the model is ready to use right now (installed locally OR cloud + signed in). */
  available?: boolean;
  /** "local_ollama" | "ollama_cloud" | "external_cloud" */
  provider?: string;
  /** True for cloud entries when the user is not signed in to Ollama. */
  requires_signin?: boolean;
  official: boolean;
  is_active?: boolean;
  operation_status?: string;
  purpose_tags: string[];
  assigned_roles?: string[];
  approximate_size_gb: number;
}

interface ModelCardProps {
  model: ModelInfo;
  onInstall?: (id: string) => void;
  onDelete?: (id: string) => void;
  onTest?: (id: string) => void;
  onAssign?: (id: string) => void;
  installedView?: boolean;
}

export function ModelCard({ model, onInstall, onDelete, onTest, onAssign, installedView }: ModelCardProps) {
  const [hovered, setHovered] = useState(false);

  return (
    <motion.div
      onHoverStart={() => setHovered(true)}
      onHoverEnd={() => setHovered(false)}
      whileHover={{ y: -2 }}
      transition={{ type: "spring", stiffness: 400, damping: 25 }}
      style={{
        padding: "20px 24px",
        background: "var(--color-bg-elevated)", // Replaced hardcoded dark background
        border: "1px solid var(--color-border-card)",
        borderRadius: 16,
        display: "flex",
        justifyContent: "space-between",
      }}
    >
      <div style={{ flex: 1, display: "flex", flexDirection: "column" }}>
        
        {/* Title */}
        <div style={{ fontSize: 18, fontWeight: 700, color: "var(--color-text-primary)", marginBottom: 8, display: "flex", alignItems: "center", gap: 10 }}>
          {model.display_name}
          {model.official && (
            <span style={{ fontSize: 10, padding: "2px 6px", borderRadius: 10, background: "var(--color-accent-subtle)", color: "var(--color-accent-primary)", fontWeight: 600 }}>
              OFFICIAL
            </span>
          )}
          {model.provider === "ollama_cloud" && (
            <span style={{
              fontSize: 10, padding: "2px 8px", borderRadius: 10,
              background: "rgba(56,189,248,0.18)", color: "#38bdf8",
              fontWeight: 700, letterSpacing: 0.5,
              display: "inline-flex", alignItems: "center", gap: 4,
            }}>
              <Cloud size={10} /> CLOUD
            </span>
          )}
        </div>

        {/* Description */}
        <div style={{ fontSize: 13, color: "var(--color-text-tertiary)", marginBottom: 14, lineHeight: 1.4, maxWidth: "80%" }}>
          {model.short_description}
        </div>

        {/* Tags */}
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 16 }}>
          {model.purpose_tags.map(tag => (
            <span key={tag} style={{ fontSize: 11, padding: "3px 10px", borderRadius: 12, background: "var(--color-bg-input)", color: "var(--color-text-secondary)" }}>
              {tag}
            </span>
          ))}
          {installedView && model.assigned_roles && model.assigned_roles.length > 0 && model.assigned_roles.map(role => (
            <span key={role} style={{ fontSize: 11, padding: "3px 10px", borderRadius: 12, background: "rgba(255, 107, 61, 0.15)", color: "var(--color-accent-goals)", fontWeight: 600 }}>
              {role}
            </span>
          ))}
        </div>

        {/* Action Buttons */}
        <div style={{ display: "flex", gap: 10, alignItems: "center", marginTop: "auto" }}>
          {installedView ? (
            <>
              <motion.button
                whileHover={{ opacity: 0.9 }} whileTap={{ scale: 0.95 }}
                onClick={() => onTest?.(model.id)}
                style={{ padding: "8px 16px", borderRadius: 20, background: "rgba(168, 85, 247, 0.15)", color: "#c084fc", border: "none", cursor: "pointer", fontSize: 12, fontWeight: 600, display: "flex", alignItems: "center", gap: 6 }}
              >
                <Play size={14} fill="currentColor" /> Test
              </motion.button>
              <motion.button
                whileHover={{ opacity: 0.9 }} whileTap={{ scale: 0.95 }}
                onClick={() => onAssign?.(model.id)}
                style={{ padding: "8px 16px", borderRadius: 20, background: "rgba(45, 110, 255, 0.15)", color: "var(--color-accent-primary)", border: "none", cursor: "pointer", fontSize: 12, fontWeight: 600, display: "flex", alignItems: "center", gap: 6 }}
              >
                <Settings size={14} /> Assign Role
              </motion.button>
              {model.provider !== "ollama_cloud" && (
                <motion.button
                  whileHover={{ opacity: 0.9 }} whileTap={{ scale: 0.95 }}
                  onClick={() => onDelete?.(model.id)}
                  style={{ padding: "8px 16px", borderRadius: 20, background: "rgba(239, 68, 68, 0.1)", color: "var(--color-status-error)", border: "none", cursor: "pointer", fontSize: 12, fontWeight: 600, display: "flex", alignItems: "center", gap: 6 }}
                >
                  <Trash2 size={14} /> Delete
                </motion.button>
              )}
            </>
          ) : (
            <>
              {model.provider === "ollama_cloud" ? (
                model.requires_signin ? (
                  <span style={{
                    fontSize: 12, color: "#facc15",
                    display: "flex", alignItems: "center", gap: 6, fontWeight: 600, padding: "8px 0",
                  }}>
                    <LogIn size={14} /> Sign in to Ollama to use
                  </span>
                ) : model.installed ? (
                  <span style={{
                    fontSize: 12, color: "#22c55e",
                    display: "flex", alignItems: "center", gap: 6, fontWeight: 600, padding: "8px 0",
                  }}>
                    <CheckCircle2 size={14} /> Pulled · Ready
                  </span>
                ) : (
                  <motion.button
                    whileHover={{ opacity: 0.9 }} whileTap={{ scale: 0.95 }}
                    onClick={() => onInstall?.(model.id)}
                    disabled={model.operation_status === "installing"}
                    style={{
                      padding: "8px 20px", borderRadius: 20,
                      background: model.operation_status === "installing" ? "rgba(56,189,248,0.18)" : "#38bdf8",
                      color: model.operation_status === "installing" ? "#38bdf8" : "#0a0f19",
                      border: "none", cursor: model.operation_status === "installing" ? "default" : "pointer",
                      fontSize: 13, fontWeight: 600,
                      display: "flex", alignItems: "center", gap: 6,
                    }}
                  >
                    <Download size={14} />
                    {model.operation_status === "installing" ? "Installing…" : "Install"}
                  </motion.button>
                )
              ) : model.installed ? (
                <span style={{ fontSize: 12, color: "var(--color-status-healthy)", display: "flex", alignItems: "center", gap: 6, fontWeight: 600, padding: "8px 0" }}>
                  <CheckCircle2 size={16} /> Installed
                </span>
              ) : (
                <motion.button
                  whileHover={{ opacity: 0.9 }} whileTap={{ scale: 0.95 }}
                  onClick={() => onInstall?.(model.id)}
                  style={{ padding: "8px 24px", borderRadius: 20, background: "#10b981", color: "#ffffff", border: "none", cursor: "pointer", fontSize: 13, fontWeight: 600 }}
                >
                  Install
                </motion.button>
              )}
              {/* For cloud models we still expose Test + Assign Role inline. */}
              {model.provider === "ollama_cloud" && !model.requires_signin && (
                <>
                  <motion.button
                    whileHover={{ opacity: 0.9 }} whileTap={{ scale: 0.95 }}
                    onClick={() => onTest?.(model.id)}
                    style={{ padding: "8px 16px", borderRadius: 20, background: "rgba(168, 85, 247, 0.15)", color: "#c084fc", border: "none", cursor: "pointer", fontSize: 12, fontWeight: 600, display: "flex", alignItems: "center", gap: 6 }}
                  >
                    <Play size={14} fill="currentColor" /> Test
                  </motion.button>
                  <motion.button
                    whileHover={{ opacity: 0.9 }} whileTap={{ scale: 0.95 }}
                    onClick={() => onAssign?.(model.id)}
                    style={{ padding: "8px 16px", borderRadius: 20, background: "rgba(45, 110, 255, 0.15)", color: "var(--color-accent-primary)", border: "none", cursor: "pointer", fontSize: 12, fontWeight: 600, display: "flex", alignItems: "center", gap: 6 }}
                  >
                    <Settings size={14} /> Assign Role
                  </motion.button>
                </>
              )}
            </>
          )}
        </div>

      </div>

      <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", justifyContent: "space-between", textAlign: "right" }}>
        
        {/* Size info at top right */}
        <div style={{ fontSize: 13, color: "var(--color-text-muted)" }}>
          {model.provider === "ollama_cloud"
            ? `${model.parameter_size} • Cloud`
            : `${model.parameter_size} • ~${model.approximate_size_gb} GB`}
        </div>

        {/* Model ID at bottom right */}
        <div style={{ fontSize: 14, color: "var(--color-text-dim)", fontFamily: "var(--font-mono)", fontWeight: 600, marginTop: "auto" }}>
          {model.id}
        </div>
      </div>
      
    </motion.div>
  );
}
