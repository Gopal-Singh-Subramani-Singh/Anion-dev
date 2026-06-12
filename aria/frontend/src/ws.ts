// WebSocket client for ARIA's voice channel (`/ws/voice`).
// Auto-reconnects with backoff. Exposes typed event callbacks.

export type AriaServerMessage =
  | { type: "ready"; app: string }
  | { type: "state"; state: "idle" | "listening" | "thinking" | "speaking" | "error" }
  | { type: "aria_text"; text: string; tts?: TTSPayload; is_confirmation?: boolean }
  | { type: "aria_text_delta"; text: string }
  | { type: "aria_text_done"; text: string }
  | { type: "action_started"; action: string; args: string[] }
  | { type: "action_pending"; action: string; args: string[]; pending_id: string; prompt: string }
  | { type: "action_finished"; action: string; ok: boolean; result: string; data?: unknown }
  | { type: "work_started"; task: WorkTaskEvent }
  | { type: "work_log"; task_id: string; line: string }
  | { type: "work_finished"; task: WorkTaskEvent }
  | { type: "proactive"; message: string; suggestion?: string; severity?: "info" | "nudge" | "alert" }
  | { type: "vision_capture_request"; id: string; prompt: string }
  | { type: "pong"; t: number }
  | { type: "error"; message: string };

export type TTSPayload = {
  mode: "browser" | "audio_b64" | "local";
  text: string;
  audio_b64?: string | null;
  mime_type?: string | null;
  note?: string | null;
};

export type WorkTaskEvent = {
  id: string;
  label: string;
  status: string;
  started_at?: number;
  finished_at?: number;
  log?: string[];
  result?: unknown;
  error?: string | null;
};

export type ConnectionStatus = "connecting" | "open" | "closed";

export type AriaWSCallbacks = {
  onMessage?: (msg: AriaServerMessage) => void;
  onStatus?: (status: ConnectionStatus) => void;
  onError?: (err: Event) => void;
};

export class AriaWebSocket {
  private url: string;
  private ws: WebSocket | null = null;
  private callbacks: AriaWSCallbacks;
  private reconnectAttempt = 0;
  private reconnectTimer: number | null = null;
  private intentionallyClosed = false;
  private pingTimer: number | null = null;

  constructor(callbacks: AriaWSCallbacks = {}) {
    this.callbacks = callbacks;
    this.url = this.computeUrl();
  }

  private computeUrl(): string {
    // Vite proxies /ws to the backend.
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    return `${proto}//${window.location.host}/ws/voice`;
  }

  connect(): void {
    this.intentionallyClosed = false;
    this.callbacks.onStatus?.("connecting");
    let ws: WebSocket;
    try {
      ws = new WebSocket(this.url);
    } catch (err) {
      console.warn("[aria] ws construct failed", err);
      this.scheduleReconnect();
      return;
    }
    this.ws = ws;

    ws.addEventListener("open", () => {
      this.reconnectAttempt = 0;
      this.callbacks.onStatus?.("open");
      this.startPing();
    });

    ws.addEventListener("message", (ev) => {
      let parsed: AriaServerMessage | null = null;
      try {
        parsed = JSON.parse(ev.data) as AriaServerMessage;
      } catch (err) {
        console.warn("[aria] bad ws json", err);
        return;
      }
      if (parsed) this.callbacks.onMessage?.(parsed);
    });

    ws.addEventListener("close", () => {
      this.stopPing();
      this.callbacks.onStatus?.("closed");
      if (!this.intentionallyClosed) this.scheduleReconnect();
    });

    ws.addEventListener("error", (err) => {
      console.warn("[aria] ws error", err);
      this.callbacks.onError?.(err);
    });
  }

  private scheduleReconnect(): void {
    if (this.reconnectTimer !== null) return;
    this.reconnectAttempt += 1;
    const delay = Math.min(8000, 500 * Math.pow(2, this.reconnectAttempt));
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, delay);
  }

  private startPing(): void {
    this.stopPing();
    this.pingTimer = window.setInterval(() => {
      this.send({ type: "ping" });
    }, 25_000);
  }

  private stopPing(): void {
    if (this.pingTimer !== null) {
      window.clearInterval(this.pingTimer);
      this.pingTimer = null;
    }
  }

  send(message: Record<string, unknown>): boolean {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return false;
    try {
      this.ws.send(JSON.stringify(message));
      return true;
    } catch (err) {
      console.warn("[aria] ws send failed", err);
      return false;
    }
  }

  sendUserText(text: string, conversationId = "default"): boolean {
    return this.send({
      type: "user_text",
      text,
      conversation_id: conversationId,
    });
  }

  close(): void {
    this.intentionallyClosed = true;
    this.stopPing();
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.ws?.close();
    this.ws = null;
  }
}
