import React from "react";
import { AriaCoreImage } from "./AriaCoreImage";
import { AriaState } from "../../lib/aria/sphereRenderer";

interface Props {
  state: AriaState;
  label: string;
  caption: React.ReactNode;
  selected: boolean;
  onSelect: (s: AriaState) => void;
}

export function AriaStateCard({ state, label, caption, selected, onSelect }: Props) {
  return (
    <button
      type="button"
      className={`aria-state-card${selected ? " aria-state-card--selected" : ""}`}
      onClick={() => onSelect(state)}
      aria-pressed={selected}
    >
      <div className="aria-state-card__label mono">{label}</div>
      <div className="aria-state-card__orb">
        <AriaCoreImage state={state} size={104} particleDensity={0.4} />
      </div>
      <div className="aria-state-card__caption">{caption}</div>
    </button>
  );
}
