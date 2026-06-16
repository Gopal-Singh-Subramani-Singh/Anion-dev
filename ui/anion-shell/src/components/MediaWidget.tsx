import React, { useEffect, useState, useCallback, useRef } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  Play,
  Pause,
  SkipForward,
  SkipBack,
  Music,
  Volume2,
  Disc3,
} from "lucide-react";
import {
  getMediaStatus,
  playMedia,
  pauseMedia,
  nextMedia,
  previousMedia,
  openMediaPlaylist,
  syncMediaState,
} from "../lib/api";
import { useClickOutside } from "../hooks/useClickOutside";

interface TrackInfo {
  title: string;
  artist: string;
  album: string;
  cover_url: string;
  is_playing: boolean;
  provider: string;
  player: string;
  position_seconds: number;
  duration_seconds: number;
  /** Legacy field name from some backends */
  status?: string;
}

interface MediaState {
  track: TrackInfo;
  config: any;
}

/**
 * MediaWidget — compact header pill (only when media playing)
 *               or expanded card (profile menu, always visible)
 */
export function MediaWidget({
  alwaysShow = false,
}: {
  alwaysShow?: boolean;
}) {
  const [media, setMedia] = useState<MediaState | null>(null);

  const refresh = useCallback(async () => {
    try {
      const res = await getMediaStatus();
      setMedia(res || null);
    } catch {
      setMedia(null);
    }
  }, []);

  useEffect(() => {
    refresh();
    const id = setInterval(refresh, 3000);
    return () => clearInterval(id);
  }, [refresh]);

  const isActive = !!media?.track?.title || !!media?.config?.embed_url;

  // ── header pill mode ───────────────────────────────────
  if (!alwaysShow) {
    if (!isActive) return null;
    return <MediaHeaderPill media={media!} onRefresh={refresh} />;
  }

  // ── expanded card mode ─────────────────────────────────
  return (
    <MediaCard media={media} onRefresh={refresh} />
  );
}

/* ─── Compact header pill ──────────────────────────────── */
function MediaHeaderPill({
  media,
  onRefresh,
}: {
  media: MediaState;
  onRefresh: () => void;
}) {
  const track = media.track;
  const isPlaying = track.is_playing || track.status === "Playing";
  const embedUrl = media.config?.embed_url;
  const [activeSrc, setActiveSrc] = useState(embedUrl);
  const [showEmbed, setShowEmbed] = useState(false);
  const embedRef = useRef<HTMLDivElement>(null);
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const ytPlayer = useRef<any>(null);

  useEffect(() => {
    if (!embedUrl) return;
    const getBaseUrl = (url: string) => url.replace(/&start=\d+/, "");
    if (!activeSrc || getBaseUrl(activeSrc) !== getBaseUrl(embedUrl)) {
      setActiveSrc(embedUrl);
      ytPlayer.current = null;
    }
  }, [embedUrl, activeSrc]);
  
  useClickOutside(embedRef, () => setShowEmbed(false));

  useEffect(() => {
    if (!embedUrl || !embedUrl.includes("youtube.com")) return;
    
    const initYT = () => {
      if ((window as any).YT && (window as any).YT.Player && iframeRef.current) {
        if (ytPlayer.current) return;
        ytPlayer.current = new (window as any).YT.Player(iframeRef.current, {
          events: {}
        });
      }
    };

    if (!(window as any).YT) {
      const tag = document.createElement("script");
      tag.src = "https://www.youtube.com/iframe_api";
      const first = document.getElementsByTagName("script")[0];
      if (first && first.parentNode) {
        first.parentNode.insertBefore(tag, first);
      } else {
        document.head.appendChild(tag);
      }
      (window as any).onYouTubeIframeAPIReady = initYT;
    } else {
      setTimeout(initYT, 1000); // Wait a sec for iframe to render
    }

    const interval = setInterval(() => {
      if (ytPlayer.current && typeof ytPlayer.current.getCurrentTime === "function") {
        const time = ytPlayer.current.getCurrentTime();
        if (time > 0) {
          syncMediaState(time);
        }
      }
    }, 10000);

    return () => clearInterval(interval);
  }, [embedUrl]);

  const act = async (fn: () => Promise<any>) => {
    await fn();
    setTimeout(onRefresh, 350);
  };

  if (embedUrl) {
    return (
      <div style={{ position: "relative", display: "flex", alignItems: "center" }} ref={embedRef}>
        <button
          onClick={() => setShowEmbed(!showEmbed)}
          style={{
            display: "flex",
            alignItems: "center",
            gap: 6,
            padding: "0 10px",
            height: 28,
            background: showEmbed ? "var(--color-accent-primary)" : "var(--color-bg-card)",
            border: "1px solid",
            borderColor: showEmbed ? "var(--color-accent-primary)" : "var(--color-border-subtle)",
            borderRadius: "var(--radius-md)",
            cursor: "pointer",
            color: showEmbed ? "#fff" : "var(--color-text-primary)",
            fontSize: "var(--text-xs)",
            fontWeight: 600,
            transition: "all 0.2s ease",
          }}
        >
          <Disc3 size={12} style={{ color: showEmbed ? "#fff" : "var(--color-accent-primary)" }} />
          <span>Web Player</span>
        </button>
        <button
          onClick={(e) => { e.stopPropagation(); openMediaPlaylist("unknown", ""); }}
          title="Close Web Player"
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            width: 28,
            height: 28,
            background: "transparent",
            border: "none",
            cursor: "pointer",
            color: "var(--color-text-muted)",
            marginLeft: 2,
          }}
        >
          ✕
        </button>

        <div
          style={{
            position: "absolute",
            top: "calc(100% + 8px)",
            right: 0,
            width: 300,
            background: "var(--color-bg-surface-glass)",
            backdropFilter: "blur(24px) saturate(180%)",
            WebkitBackdropFilter: "blur(24px) saturate(180%)",
            border: "1px solid var(--color-border-strong)",
            borderRadius: 12,
            overflow: "hidden",
            boxShadow: "var(--shadow-overlay)",
            zIndex: 100,
            opacity: showEmbed ? 1 : 0,
            pointerEvents: showEmbed ? "auto" : "none",
            transform: showEmbed ? "translateY(0)" : "translateY(-4px)",
            transition: "all 0.2s cubic-bezier(0.16, 1, 0.3, 1)",
          }}
        >
          <div style={{ padding: "8px 12px", borderBottom: "1px solid var(--color-border-subtle)", display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span style={{ fontSize: 11, fontWeight: 600 }}>Web Player</span>
            <button onClick={() => setShowEmbed(false)} style={{ background: "transparent", border: "none", color: "var(--color-text-muted)", cursor: "pointer", padding: 0 }}>✕</button>
          </div>
          <iframe 
            ref={iframeRef}
            src={activeSrc || embedUrl}
            width="100%"
            height={embedUrl.includes("spotify") ? 152 : 160}
            frameBorder="0"
            allow="autoplay; clipboard-write; encrypted-media; fullscreen; picture-in-picture"
            style={{ display: "block" }}
          />
        </div>
      </div>
    );
  }

  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: 6,
        padding: "0 10px",
        height: 28,
        background: "var(--color-bg-card)",
        border: "1px solid var(--color-border-subtle)",
        borderRadius: "var(--radius-md)",
        maxWidth: 260,
        transition: "border-color 0.2s ease",
      }}
      title={`${track.artist ? `${track.artist} — ` : ""}${track.title}`}
    >
      {/* spinning disc */}
      <Disc3
        size={12}
        style={{
          color: "var(--color-accent-primary)",
          flexShrink: 0,
          animation: isPlaying
            ? "media-spin 3s linear infinite"
            : "none",
        }}
      />
      {/* track info */}
      <span
        style={{
          fontSize: "var(--text-xs)",
          fontWeight: 500,
          color: "var(--color-text-primary)",
          overflow: "hidden",
          textOverflow: "ellipsis",
          whiteSpace: "nowrap",
          maxWidth: 130,
          flex: 1,
        }}
      >
        {track.title}
      </span>
      {track.artist && (
        <span
          style={{
            fontSize: "var(--text-2xs)",
            color: "var(--color-text-muted)",
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
            maxWidth: 70,
          }}
        >
          {track.artist}
        </span>
      )}
      <div
        style={{
          width: 1,
          height: 14,
          background: "var(--color-border-subtle)",
          margin: "0 1px",
        }}
      />
      <CtrlBtn onClick={() => act(previousMedia)} title="Previous">
        <SkipBack size={10} />
      </CtrlBtn>
      <CtrlBtn
        onClick={() => act(isPlaying ? pauseMedia : playMedia)}
        title={isPlaying ? "Pause" : "Play"}
      >
        {isPlaying ? <Pause size={11} /> : <Play size={11} />}
      </CtrlBtn>
      <CtrlBtn onClick={() => act(nextMedia)} title="Next">
        <SkipForward size={10} />
      </CtrlBtn>
    </div>
  );
}

/* ─── Expanded card for profile menu ───────────────────── */
function MediaCard({
  media,
  onRefresh,
}: {
  media: MediaState | null;
  onRefresh: () => void;
}) {
  const [playlistUrl, setPlaylistUrl] = useState("");
  
  const track = media?.track;
  const embedUrl = media?.config?.embed_url;
  const isActive = !!track?.title;
  const isPlaying =
    track?.is_playing || track?.status === "Playing";

  const act = async (fn: () => Promise<any>) => {
    await fn();
    setTimeout(onRefresh, 350);
  };

  const handleOpenPlaylist = async () => {
    if (!playlistUrl.trim()) return;
    let provider = "unknown";
    if (playlistUrl.includes("spotify")) provider = "spotify";
    if (playlistUrl.includes("youtube") || playlistUrl.includes("youtu.be")) provider = "youtube";
    await openMediaPlaylist(provider, playlistUrl);
    setPlaylistUrl("");
    setTimeout(onRefresh, 1000);
  };

  const formatTime = (sec: number) => {
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return `${m}:${s.toString().padStart(2, "0")}`;
  };

  const progress =
    track && track.duration_seconds > 0
      ? track.position_seconds / track.duration_seconds
      : 0;

  return (
    <div
      style={{
        padding: "12px 14px",
        borderRadius: 12,
        background: "var(--color-bg-panel)",
        border: "1px solid var(--color-border-subtle)",
        display: "flex",
        flexDirection: "column",
        gap: 10,
        transition: "border-color 0.2s ease",
      }}
    >
      {/* header */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: 8,
        }}
      >
        <Volume2
          size={14}
          style={{
            color: isActive
              ? "var(--color-accent-primary)"
              : "var(--color-text-muted)",
            flexShrink: 0,
          }}
        />
        <span
          style={{
            fontSize: 12,
            fontWeight: 600,
            color: "var(--color-text-primary)",
          }}
        >
          Now Playing
        </span>
        {isActive && track?.provider && track.provider !== "unknown" && (
          <span
            style={{
              fontSize: 10,
              fontWeight: 600,
              color: "var(--color-text-muted)",
              background: "var(--color-bg-elevated)",
              padding: "1px 6px",
              borderRadius: 4,
              textTransform: "capitalize",
              letterSpacing: "0.3px",
              marginLeft: "auto",
            }}
          >
            {track.provider}
          </span>
        )}
      </div>

      {isActive ? (
        <>
          {/* track info */}
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            {/* album art or disc icon */}
            <div
              style={{
                width: 40,
                height: 40,
                borderRadius: 8,
                background:
                  track?.cover_url
                    ? `url(${track.cover_url}) center/cover`
                    : "linear-gradient(135deg, var(--color-accent-subtle), var(--color-bg-elevated))",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                flexShrink: 0,
                border: "1px solid var(--color-border-subtle)",
                overflow: "hidden",
              }}
            >
              {!track?.cover_url && (
                <Disc3
                  size={18}
                  style={{
                    color: "var(--color-accent-primary)",
                    animation: isPlaying
                      ? "media-spin 3s linear infinite"
                      : "none",
                  }}
                />
              )}
            </div>
            <div
              style={{
                flex: 1,
                minWidth: 0,
                display: "flex",
                flexDirection: "column",
                gap: 2,
              }}
            >
              <span
                style={{
                  fontSize: 13,
                  fontWeight: 600,
                  color: "var(--color-text-primary)",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
              >
                {track!.title}
              </span>
              {track!.artist && (
                <span
                  style={{
                    fontSize: 11,
                    color: "var(--color-text-muted)",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                  }}
                >
                  {track!.artist}
                  {track!.album ? ` · ${track!.album}` : ""}
                </span>
              )}
            </div>
          </div>

          {/* progress bar */}
          {track!.duration_seconds > 0 && (
            <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
              <div
                style={{
                  height: 3,
                  borderRadius: 2,
                  background: "var(--color-border-subtle)",
                  overflow: "hidden",
                }}
              >
                <div
                  style={{
                    height: "100%",
                    width: `${(progress * 100).toFixed(1)}%`,
                    background: "var(--color-accent-primary)",
                    borderRadius: 2,
                    transition: "width 3s linear",
                  }}
                />
              </div>
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  fontSize: 10,
                  fontFamily: "var(--font-mono)",
                  color: "var(--color-text-muted)",
                }}
              >
                <span>{formatTime(track!.position_seconds)}</span>
                <span>{formatTime(track!.duration_seconds)}</span>
              </div>
            </div>
          )}

          {/* controls */}
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              gap: 8,
            }}
          >
            <CardBtn onClick={() => act(previousMedia)} title="Previous">
              <SkipBack size={13} />
            </CardBtn>
            <button
              onClick={(e) => {
                e.stopPropagation();
                act(isPlaying ? pauseMedia : playMedia);
              }}
              title={isPlaying ? "Pause" : "Play"}
              style={{
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                width: 32,
                height: 32,
                borderRadius: "50%",
                border: "none",
                background: "var(--color-accent-primary)",
                color: "#fff",
                cursor: "pointer",
                transition: "filter 0.15s ease",
              }}
              onMouseEnter={(e) =>
                (e.currentTarget.style.filter = "brightness(1.15)")
              }
              onMouseLeave={(e) =>
                (e.currentTarget.style.filter = "none")
              }
            >
              {isPlaying ? <Pause size={15} /> : <Play size={15} />}
            </button>
            <CardBtn onClick={() => act(nextMedia)} title="Next">
              <SkipForward size={13} />
            </CardBtn>
          </div>
        </>
      ) : embedUrl ? (
        /* Web Player State - Informational ONLY to prevent double-render/unmounts */
        <div style={{ padding: "16px 0", width: "100%", display: "flex", flexDirection: "column", gap: 12, alignItems: "center", textAlign: "center" }}>
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <Disc3 size={20} style={{ color: "var(--color-accent-primary)" }} />
            <span style={{ fontSize: 12, fontWeight: 600, color: "var(--color-text-primary)" }}>Web Player Active</span>
          </div>
          <span style={{ fontSize: 11, color: "var(--color-text-muted)", padding: "0 16px", lineHeight: 1.4 }}>
            Running in the background. Use the <b>Web Player</b> button in the top navigation bar to watch or control playback.
          </span>
          <button 
            onClick={(e) => { e.stopPropagation(); openMediaPlaylist("unknown", ""); }} 
            style={{ background: "var(--color-bg-elevated)", border: "1px solid var(--color-border-subtle)", color: "var(--color-text-primary)", cursor: "pointer", fontSize: 11, fontWeight: 600, padding: "6px 16px", borderRadius: 6, marginTop: 4 }}
            onMouseEnter={(e) => e.currentTarget.style.background = "var(--color-bg-surface)"}
            onMouseLeave={(e) => e.currentTarget.style.background = "var(--color-bg-elevated)"}
          >
            Close Web Player
          </button>
        </div>
      ) : (
        /* idle state */
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 8,
            padding: "8px 0",
          }}
        >
          <Disc3
            size={24}
            style={{ color: "var(--color-text-muted)", opacity: 0.5 }}
          />
          <span
            style={{
              fontSize: 12,
              color: "var(--color-text-muted)",
            }}
          >
            No media playing
          </span>
          <span
            style={{
              fontSize: 10,
              color: "var(--color-text-muted)",
              opacity: 0.6,
              textAlign: "center",
              lineHeight: 1.4,
            }}
          >
            Play music in Spotify, Browser, or any MPRIS player
          </span>
        </div>
      )}

      {/* Playlist Input - only show if no embed is active */}
      {!embedUrl && (
        <div style={{ marginTop: 2, display: "flex", gap: 6, paddingTop: 12, borderTop: "1px solid var(--color-border-subtle)" }}>
          <input 
            type="text" 
            value={playlistUrl}
            onChange={e => setPlaylistUrl(e.target.value)}
            onKeyDown={e => e.key === "Enter" && handleOpenPlaylist()}
            onClick={e => e.stopPropagation()}
            placeholder="Paste YouTube or Spotify URL..."
            style={{
              flex: 1,
              background: "var(--color-bg-base)",
              border: "1px solid var(--color-border-strong)",
              borderRadius: 6,
              padding: "0 10px",
              fontSize: 12,
              height: 28,
              color: "var(--color-text-primary)",
              minWidth: 0,
              outline: "none",
              transition: "border-color 0.2s ease",
            }}
            onFocus={(e) => e.target.style.borderColor = "var(--color-accent-primary)"}
            onBlur={(e) => e.target.style.borderColor = "var(--color-border-strong)"}
          />
          <button
            onClick={(e) => { e.stopPropagation(); handleOpenPlaylist(); }}
            style={{
              background: "var(--color-accent-primary)",
              border: "none",
              borderRadius: 6,
              padding: "0 12px",
              height: 28,
              fontSize: 12,
              fontWeight: 600,
              color: "#fff",
              cursor: "pointer",
              transition: "opacity 0.2s ease",
            }}
            onMouseEnter={(e) => e.currentTarget.style.opacity = "0.9"}
            onMouseLeave={(e) => e.currentTarget.style.opacity = "1"}
          >
            Play
          </button>
        </div>
      )}
    </div>
  );
}

/* ─── tiny control button (header) ─────────────────────── */
function CtrlBtn({
  onClick,
  title,
  children,
}: {
  onClick: () => void;
  title: string;
  children: React.ReactNode;
}) {
  return (
    <button
      onClick={(e) => {
        e.stopPropagation();
        onClick();
      }}
      title={title}
      style={{
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
        width: 18,
        height: 18,
        borderRadius: 4,
        background: "transparent",
        border: "none",
        color: "var(--color-text-secondary)",
        cursor: "pointer",
        padding: 0,
        transition: "color 0.15s ease, background 0.15s ease",
      }}
      onMouseEnter={(e) => {
        e.currentTarget.style.background = "var(--color-bg-elevated)";
        e.currentTarget.style.color = "var(--color-text-primary)";
      }}
      onMouseLeave={(e) => {
        e.currentTarget.style.background = "transparent";
        e.currentTarget.style.color = "var(--color-text-secondary)";
      }}
    >
      {children}
    </button>
  );
}

/* ─── card control button (profile menu) ───────────────── */
function CardBtn({
  onClick,
  title,
  children,
}: {
  onClick: () => void;
  title: string;
  children: React.ReactNode;
}) {
  return (
    <button
      onClick={(e) => {
        e.stopPropagation();
        onClick();
      }}
      title={title}
      style={{
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
        width: 28,
        height: 28,
        borderRadius: "50%",
        border: "1px solid var(--color-border-subtle)",
        background: "transparent",
        color: "var(--color-text-secondary)",
        cursor: "pointer",
        padding: 0,
        transition: "all 0.15s ease",
      }}
      onMouseEnter={(e) => {
        e.currentTarget.style.background = "var(--color-bg-elevated)";
        e.currentTarget.style.color = "var(--color-text-primary)";
        e.currentTarget.style.borderColor = "var(--color-border-strong)";
      }}
      onMouseLeave={(e) => {
        e.currentTarget.style.background = "transparent";
        e.currentTarget.style.color = "var(--color-text-secondary)";
        e.currentTarget.style.borderColor = "var(--color-border-subtle)";
      }}
    >
      {children}
    </button>
  );
}
