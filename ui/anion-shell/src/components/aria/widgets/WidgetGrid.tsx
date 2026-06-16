import React from "react";
import { AnimatePresence } from "framer-motion";
import { UseWidgetLayoutApi, WidgetInstance } from "../../../hooks/useWidgetLayout";
import {
  GreetingWidget,
  ClockWidget,
  SystemWidget,
  QuickActionsWidget,
} from "./StaticWidgets";
import {
  TimersWidget,
  RemindersWidget,
  NotesWidget,
  GamesWidget,
  MediaDashboardWidget,
} from "./InteractiveWidgets";
import { WeatherWidget } from "./WeatherWidget";
import { OrbWidget } from "./OrbWidget";

interface Props {
  layout: UseWidgetLayoutApi;
  editing: boolean;
}

export function WidgetGrid({ layout, editing }: Props) {
  const sharedFor = (w: WidgetInstance) => ({
    instance: w,
    editing,
    onRemove: () => layout.remove(w.id),
    onMoveUp: () => layout.move(w.id, "up"),
    onMoveDown: () => layout.move(w.id, "down"),
    onSpanChange: (span: 1 | 2 | 3 | 4) => layout.setSpan(w.id, span),
    onUpdateConfig: (patch: Record<string, any>) => layout.updateConfig(w.id, patch),
  });

  return (
    <div className="aria-widget-grid">
      <AnimatePresence>
        {layout.layout.map((w) => {
          const props = sharedFor(w);
          switch (w.kind) {
            case "greeting":      return <GreetingWidget       key={w.id} {...props} />;
            case "clock":         return <ClockWidget          key={w.id} {...props} />;
            case "weather":       return <WeatherWidget        key={w.id} {...props} />;
            case "timers":        return <TimersWidget         key={w.id} {...props} />;
            case "reminders":     return <RemindersWidget      key={w.id} {...props} />;
            case "system":        return <SystemWidget         key={w.id} {...props} />;
            case "quick-actions": return <QuickActionsWidget   key={w.id} {...props} />;
            case "notes":         return <NotesWidget          key={w.id} {...props} />;
            case "games":         return <GamesWidget          key={w.id} {...props} />;
            case "media":         return <MediaDashboardWidget key={w.id} {...props} />;
            case "orb":           return <OrbWidget            key={w.id} {...props} />;
            default:              return null;
          }
        })}
      </AnimatePresence>
    </div>
  );
}
