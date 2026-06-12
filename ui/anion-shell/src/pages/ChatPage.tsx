import React, { useState, useEffect, useRef } from "react";
import { Send, Sparkles } from "lucide-react";
import { sendAssistantRequest, getGreeting } from "../lib/api";
import { Message } from "../lib/types";
import { EmptyState } from "../components/EmptyState";

export function ChatPage() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const streamRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    getGreeting().then((g) => {
      if (g) {
        setMessages([{ id: "greeting", role: "assistant", content: g }]);
      }
    });
  }, []);

  // Keep the conversation pinned to the bottom on new messages.
  useEffect(() => {
    if (!streamRef.current) return;
    streamRef.current.scrollTop = streamRef.current.scrollHeight;
  }, [messages, loading]);

  const handleSend = async () => {
    if (!input.trim() || loading) return;
    const userMsg: Message = {
      id: Date.now().toString(),
      role: "user",
      content: input,
    };
    setMessages((prev) => [...prev, userMsg]);
    setInput("");
    setLoading(true);
    try {
      const resp = await sendAssistantRequest(userMsg.content);
      const asstMsg: Message = {
        id: (Date.now() + 1).toString(),
        role: "assistant",
        content: resp,
      };
      setMessages((prev) => [...prev, asstMsg]);
    } finally {
      setLoading(false);
      inputRef.current?.focus();
    }
  };

  const isEmpty = messages.length === 0 && !loading;

  return (
    <div className="chat-page">
      <div ref={streamRef} className="chat-stream">
        {isEmpty ? (
          <EmptyState
            kind="first-time"
            size="lg"
            icon={<Sparkles size={28} />}
            title="Ask Anion anything"
            body="Threads of work, files, and context are surfaced as you type. Local-first, private by default."
          />
        ) : (
          messages.map((m) => (
            <div
              key={m.id}
              className={`chat-bubble chat-bubble--${m.role}`}
              data-role={m.role}
            >
              <div className="chat-bubble__content selectable">{m.content}</div>
            </div>
          ))
        )}

        {loading && (
          <div
            className="chat-bubble chat-bubble--assistant chat-bubble--thinking"
            aria-live="polite"
          >
            <div className="chat-thinking-dots" aria-label="Thinking">
              <span />
              <span />
              <span />
            </div>
          </div>
        )}
      </div>

      <div className="chat-composer">
        <div className="chat-composer__row">
          <input
            ref={inputRef}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                handleSend();
              }
            }}
            placeholder="Ask Anion…"
            className="chat-composer__input"
            spellCheck={false}
            disabled={loading}
            aria-label="Message Anion"
          />
          <button
            type="button"
            onClick={handleSend}
            disabled={!input.trim() || loading}
            className="btn btn--primary btn--sm chat-composer__send"
            aria-label="Send message"
            title="Send (Enter)"
          >
            <Send size={14} />
          </button>
        </div>
        <div className="chat-composer__hint mono">
          Enter to send · Shift+Enter for newline · ⌘ K for command palette
        </div>
      </div>
    </div>
  );
}
