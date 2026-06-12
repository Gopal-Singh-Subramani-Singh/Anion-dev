// Settings panel logic: fetch /api/settings and render to the DOM.

export type AriaSettings = {
  app_name?: string;
  user_name?: string;
  model?: { provider?: string; name?: string; openai_compat?: boolean };
  tts?: { provider?: string; elevenlabs_configured?: boolean };
  automation?: {
    system_automation?: boolean;
    shell_commands?: boolean;
    require_confirmation?: boolean;
  };
  calendar_accounts?: string[];
  ambient?: { enabled?: boolean };
  wake?: {
    words?: string[];
    ambient_listen_default?: boolean;
  };
};

export type ConnectionStatus = "connecting" | "open" | "closed";

export class SettingsPanel {
  private modelEl = document.getElementById("set-model");
  private ttsEl = document.getElementById("set-tts");
  private micEl = document.getElementById("set-mic");
  private wakeEl = document.getElementById("set-wake");
  private confirmEl = document.getElementById("set-confirm");
  private automationEl = document.getElementById("set-automation");
  private connEl = document.getElementById("set-connection");

  /** Cached snapshot from the most recent /api/settings fetch. */
  private cached: AriaSettings | null = null;

  /** Latest cached settings, or null if no fetch has succeeded yet. */
  current(): AriaSettings | null {
    return this.cached;
  }

  setMicSupport(supported: boolean): void {
    if (!this.micEl) return;
    this.micEl.textContent = supported
      ? "browser SpeechRecognition"
      : "text only (no SpeechRecognition)";
  }

  setConnection(status: ConnectionStatus): void {
    if (!this.connEl) return;
    this.connEl.classList.remove("pill-ok", "pill-warn", "pill-err");
    if (status === "open") {
      this.connEl.classList.add("pill-ok");
      this.connEl.textContent = "open";
    } else if (status === "connecting") {
      this.connEl.classList.add("pill-warn");
      this.connEl.textContent = "connecting…";
    } else {
      this.connEl.classList.add("pill-err");
      this.connEl.textContent = "closed";
    }
  }

  render(settings: AriaSettings): void {
    if (this.modelEl) {
      const m = settings.model ?? {};
      const compat = m.openai_compat ? " · openai-compat" : "";
      this.modelEl.textContent = `${m.name ?? "?"} (${m.provider ?? "?"})${compat}`;
    }
    if (this.ttsEl) {
      const tts = settings.tts ?? {};
      const eleven = tts.elevenlabs_configured ? " · 11labs key set" : "";
      this.ttsEl.textContent = `${tts.provider ?? "?"}${eleven}`;
    }
    if (this.confirmEl) {
      const auto = settings.automation ?? {};
      this.confirmEl.textContent = auto.require_confirmation
        ? "required"
        : "auto-allow";
    }
    if (this.automationEl) {
      const auto = settings.automation ?? {};
      const parts = [];
      parts.push(`system=${auto.system_automation ? "on" : "off"}`);
      parts.push(`shell=${auto.shell_commands ? "on" : "off"}`);
      this.automationEl.textContent = parts.join(" · ");
    }
    if (this.wakeEl) {
      const wake = settings.wake ?? {};
      const words = (wake.words ?? []).slice(0, 4).join(", ");
      this.wakeEl.textContent = words.length > 0 ? words : "—";
    }
  }

  async fetch(): Promise<AriaSettings | null> {
    try {
      const resp = await fetch("/api/settings", { credentials: "omit" });
      if (!resp.ok) {
        console.warn("[aria] /api/settings status", resp.status);
        return null;
      }
      const data = (await resp.json()) as AriaSettings;
      this.cached = data;
      this.render(data);
      return data;
    } catch (err) {
      console.warn("[aria] /api/settings failed", err);
      return null;
    }
  }
}
