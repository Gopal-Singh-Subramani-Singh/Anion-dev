import React from "react";

interface InfoRowProps {
  label: string;
  children: React.ReactNode;
}

function InfoRow({ label, children }: InfoRowProps) {
  return (
    <div className="aria-info-row">
      <div className="aria-info-row__label">{label}</div>
      <div className="aria-info-row__value">{children}</div>
    </div>
  );
}

interface AriaInfoPanelProps {
  side: "left" | "right";
  children: React.ReactNode;
}

export function AriaInfoPanel({ side, children }: AriaInfoPanelProps) {
  return <aside className={`aria-info-panel aria-info-panel--${side}`}>{children}</aside>;
}

AriaInfoPanel.Row = InfoRow;
