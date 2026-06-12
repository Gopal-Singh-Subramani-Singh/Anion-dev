import React from "react";
import { Rows3, Rows2, Rows4 } from "lucide-react";
import { Density, useDensity } from "../hooks/useDensity";

const ICON: Record<Density, React.ReactNode> = {
  comfortable: <Rows3 size={14} />,
  compact: <Rows2 size={14} />,
  cozy: <Rows4 size={14} />,
};

const NEXT: Record<Density, Density> = {
  comfortable: "compact",
  compact: "cozy",
  cozy: "comfortable",
};

const LABEL: Record<Density, string> = {
  comfortable: "Comfortable",
  compact: "Compact",
  cozy: "Cozy",
};

export function DensityToggle() {
  const { density, cycle } = useDensity();
  return (
    <button
      type="button"
      className="icon-btn icon-btn--circle"
      onClick={cycle}
      aria-label={`Density: ${LABEL[density]}. Click to switch to ${LABEL[NEXT[density]]}.`}
      title={`Density: ${LABEL[density]} → ${LABEL[NEXT[density]]} (Ctrl ,)`}
    >
      {ICON[density]}
    </button>
  );
}
