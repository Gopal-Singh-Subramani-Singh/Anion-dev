import React from "react";

type Variant = "line" | "text" | "title" | "block" | "circle";

interface SkeletonProps {
  variant?: Variant;
  width?: number | string;
  height?: number | string;
  count?: number;
  gap?: number;
  className?: string;
  style?: React.CSSProperties;
}

/**
 * Token-driven shimmering placeholder. Animation auto-disables when
 * prefers-reduced-motion is set (handled in components.css).
 */
export function Skeleton({
  variant = "line",
  width,
  height,
  count = 1,
  gap = 8,
  className,
  style,
}: SkeletonProps) {
  const items = Array.from({ length: count });

  const styleFor = (idx: number): React.CSSProperties => {
    const base: React.CSSProperties = { ...style };
    if (width !== undefined) base.width = width;
    if (height !== undefined) base.height = height;
    // Vary line widths slightly for a natural "loading text" feel.
    if (variant === "text" && width === undefined) {
      const widths = ["92%", "78%", "85%", "60%"];
      base.width = widths[idx % widths.length];
    }
    return base;
  };

  if (count === 1) {
    return (
      <span
        className={`skeleton skeleton--${variant}${className ? " " + className : ""}`}
        style={styleFor(0)}
      />
    );
  }

  return (
    <span
      style={{
        display: "flex",
        flexDirection: "column",
        gap,
      }}
    >
      {items.map((_, i) => (
        <span
          key={i}
          className={`skeleton skeleton--${variant}${className ? " " + className : ""}`}
          style={styleFor(i)}
        />
      ))}
    </span>
  );
}
