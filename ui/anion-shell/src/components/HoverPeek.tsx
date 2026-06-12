import React, { useEffect, useRef, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { useReducedMotion } from "../lib/feedback";

interface Props {
  /** Content to peek when Alt is held. */
  preview: React.ReactNode;
  /** The actual element to wrap. */
  children: React.ReactNode;
  /** Delay before showing (ms). */
  delayMs?: number;
  /** Force-disable peek (e.g. on touch devices). */
  disabled?: boolean;
}

/**
 * Wraps any row/card. When the user holds Alt while the cursor is over
 * the wrapped element for longer than `delayMs`, a floating panel
 * appears anchored to the cursor.
 *
 * Why Alt instead of plain hover: in a dense workspace, hover-on-everything
 * tooltips become noise. Alt opts in.
 */
export function HoverPeek({
  preview,
  children,
  delayMs = 220,
  disabled = false,
}: Props) {
  const [open, setOpen] = useState(false);
  const [coords, setCoords] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const altRef = useRef(false);
  const timerRef = useRef<number | null>(null);
  const reducedMotion = useReducedMotion();

  // Track Alt globally so we don't need to attach to every wrapped element.
  useEffect(() => {
    if (disabled) return;
    const onDown = (e: KeyboardEvent) => {
      if (e.key === "Alt") altRef.current = true;
    };
    const onUp = (e: KeyboardEvent) => {
      if (e.key === "Alt") {
        altRef.current = false;
        setOpen(false);
        if (timerRef.current) {
          clearTimeout(timerRef.current);
          timerRef.current = null;
        }
      }
    };
    const onBlur = () => {
      altRef.current = false;
      setOpen(false);
    };
    window.addEventListener("keydown", onDown);
    window.addEventListener("keyup", onUp);
    window.addEventListener("blur", onBlur);
    return () => {
      window.removeEventListener("keydown", onDown);
      window.removeEventListener("keyup", onUp);
      window.removeEventListener("blur", onBlur);
    };
  }, [disabled]);

  const onEnter = (e: React.MouseEvent) => {
    if (disabled) return;
    setCoords({ x: e.clientX, y: e.clientY });
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => {
      if (altRef.current) setOpen(true);
    }, delayMs);
  };
  const onMove = (e: React.MouseEvent) => {
    if (open) setCoords({ x: e.clientX, y: e.clientY });
  };
  const onLeave = () => {
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    setOpen(false);
  };

  return (
    <span
      onMouseEnter={onEnter}
      onMouseMove={onMove}
      onMouseLeave={onLeave}
      className="hover-peek-host"
    >
      {children}
      <AnimatePresence>
        {open && (
          <motion.div
            className="hover-peek-card glass-panel"
            initial={
              reducedMotion ? { opacity: 0 } : { opacity: 0, scale: 0.96, y: 4 }
            }
            animate={
              reducedMotion ? { opacity: 1 } : { opacity: 1, scale: 1, y: 0 }
            }
            exit={reducedMotion ? { opacity: 0 } : { opacity: 0, scale: 0.96 }}
            transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
            style={{
              left: Math.min(coords.x + 14, window.innerWidth - 340),
              top: Math.min(coords.y + 14, window.innerHeight - 220),
            }}
            role="tooltip"
          >
            {preview}
          </motion.div>
        )}
      </AnimatePresence>
    </span>
  );
}
