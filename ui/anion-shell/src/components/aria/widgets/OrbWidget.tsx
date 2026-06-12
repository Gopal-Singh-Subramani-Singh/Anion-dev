import React from "react";
import { Orbit } from "lucide-react";
import { Widget } from "./Widget";
import { WidgetInstance } from "../../../hooks/useWidgetLayout";

interface SharedProps {
  instance: WidgetInstance;
  editing: boolean;
  onRemove: () => void;
  onMoveUp: () => void;
  onMoveDown: () => void;
  onSpanChange: (span: 1 | 2 | 3 | 4) => void;
  onUpdateConfig: (patch: Record<string, any>) => void;
}

export function OrbWidget(props: SharedProps) {
  const isLight = typeof document !== "undefined"
    && document.documentElement.classList.contains("light-mode");
  const themeParam = isLight ? "light" : "dark";

  return (
    <Widget {...props} icon={<Orbit size={14} />} title="ARIA face" subtitle="Holographic">
      <div className="widget-orb">
        <iframe
          key={themeParam}
          src={`/aria_face.html?theme=${themeParam}&compact=1`}
          title="ARIA Holographic Face (compact)"
          className="widget-orb__iframe"
        />
      </div>
    </Widget>
  );
}
