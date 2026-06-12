import React, { createContext, useContext, useEffect, useState } from "react";
import { User, onAuthStateChanged } from "firebase/auth";
import { auth } from "../lib/firebase";

const API_BASE = `http://127.0.0.1:${(window as any).__ANION_HTTP_PORT__ || 9120}`;

interface AuthContextType {
  currentUser: User | null;
  loading: boolean;
  syncStatus: "idle" | "syncing" | "synced" | "error";
}

const AuthContext = createContext<AuthContextType>({ currentUser: null, loading: true, syncStatus: "idle" });

export function useAuth() {
  return useContext(AuthContext);
}

/**
 * Bridge the Firebase user profile + ID token to the Python backend.
 * This enables cross-device cloud sync via Firestore.
 */
async function syncAuthToBackend(user: User | null): Promise<void> {
  if (!user) {
    // User signed out — notify backend
    try {
      await fetch(`${API_BASE}/api/auth/signout`, { method: "POST" });
    } catch {
      // Backend may not be running yet
    }
    return;
  }

  try {
    // Get a fresh ID token
    const idToken = await user.getIdToken(/* forceRefresh */ true);

    await fetch(`${API_BASE}/api/auth/sync`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        uid: user.uid,
        email: user.email || "",
        displayName: user.displayName || "",
        photoURL: user.photoURL || "",
        idToken,
      }),
    });
  } catch (err) {
    console.warn("[AuthContext] Failed to sync auth to backend:", err);
  }
}

/**
 * Periodically refresh the ID token (every 50 minutes — tokens expire at 60).
 */
function startTokenRefreshLoop(user: User): () => void {
  const REFRESH_INTERVAL = 50 * 60 * 1000; // 50 minutes
  const timer = setInterval(async () => {
    try {
      const idToken = await user.getIdToken(true);
      await fetch(`${API_BASE}/api/auth/refresh_token`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ idToken }),
      });
    } catch {
      // Silently ignore — next cycle will retry
    }
  }, REFRESH_INTERVAL);

  return () => clearInterval(timer);
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [currentUser, setCurrentUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [syncStatus, setSyncStatus] = useState<"idle" | "syncing" | "synced" | "error">("idle");

  useEffect(() => {
    let cleanupRefresh: (() => void) | null = null;

    const unsubscribe = onAuthStateChanged(auth, async (user) => {
      setCurrentUser(user);
      setLoading(false);

      // Clean up previous token refresh loop
      if (cleanupRefresh) {
        cleanupRefresh();
        cleanupRefresh = null;
      }

      // Bridge auth state to Python backend
      setSyncStatus("syncing");
      try {
        await syncAuthToBackend(user);
        setSyncStatus(user ? "synced" : "idle");
      } catch {
        setSyncStatus("error");
      }

      // Start token refresh loop for signed-in users
      if (user) {
        cleanupRefresh = startTokenRefreshLoop(user);
      }
    });

    return () => {
      unsubscribe();
      if (cleanupRefresh) cleanupRefresh();
    };
  }, []);

  return (
    <AuthContext.Provider value={{ currentUser, loading, syncStatus }}>
      {!loading && children}
    </AuthContext.Provider>
  );
}
