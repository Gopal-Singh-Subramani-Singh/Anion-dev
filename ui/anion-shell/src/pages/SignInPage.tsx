import React, { useState } from "react";
import { signInWithGoogle } from "../lib/firebase";
import { motion } from "framer-motion";
import { Shield } from "lucide-react";
import "../styles/globals.css";

export function SignInPage() {
  const [error, setError] = useState<string>("");
  const [loading, setLoading] = useState(false);

  const handleSignIn = async () => {
    try {
      setError("");
      setLoading(true);
      await signInWithGoogle();
    } catch (err: any) {
      if (err.code === "auth/invalid-api-key") {
         setError("Firebase configuration is missing. Please add your credentials in lib/firebase.ts");
      } else {
         setError(`Failed to sign in: ${err.message || err.code || "Unknown error"}`);
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="signin-container" style={{
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      height: "100vh",
      width: "100vw",
      backgroundColor: "var(--color-base)",
      color: "var(--color-text)",
      fontFamily: "var(--font-primary)",
    }}>
      <motion.div 
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.5 }}
        style={{
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          padding: "40px",
          backgroundColor: "var(--color-surface)",
          borderRadius: "16px",
          boxShadow: "0 8px 32px rgba(0, 0, 0, 0.2)",
          border: "1px solid var(--color-border)",
          maxWidth: "400px",
          textAlign: "center"
        }}
      >
        <div style={{
          width: "64px",
          height: "64px",
          borderRadius: "50%",
          backgroundColor: "var(--color-primary)",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          marginBottom: "24px"
        }}>
          <Shield size={32} color="#ffffff" />
        </div>
        
        <h1 style={{ fontSize: "24px", fontWeight: "600", margin: "0 0 8px 0" }}>
          Welcome to Anion
        </h1>
        <p style={{ fontSize: "14px", color: "var(--color-text-muted)", margin: "0 0 32px 0" }}>
          Please sign in to authenticate with Firebase and sync your workspace.
        </p>

        {error && (
          <div style={{
            padding: "12px",
            backgroundColor: "rgba(239, 68, 68, 0.1)",
            color: "#ef4444",
            borderRadius: "8px",
            fontSize: "13px",
            marginBottom: "24px",
            border: "1px solid rgba(239, 68, 68, 0.2)"
          }}>
            {error}
          </div>
        )}

        <button 
          onClick={handleSignIn}
          disabled={loading}
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            gap: "12px",
            width: "100%",
            padding: "12px",
            backgroundColor: "var(--color-primary)",
            color: "#ffffff",
            border: "none",
            borderRadius: "8px",
            fontSize: "15px",
            fontWeight: "500",
            cursor: loading ? "not-allowed" : "pointer",
            opacity: loading ? 0.7 : 1,
            transition: "opacity 0.2s"
          }}
        >
          {loading ? "Signing in..." : "Continue with Google"}
        </button>
      </motion.div>
    </div>
  );
}
