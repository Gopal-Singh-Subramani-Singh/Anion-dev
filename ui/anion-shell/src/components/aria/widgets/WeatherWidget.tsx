import React, { useEffect, useState } from "react";
import { Cloud, CloudRain, Sun, Snowflake, CloudFog, Wind } from "lucide-react";
import { Widget } from "./Widget";
import { WidgetInstance } from "../../../hooks/useWidgetLayout";
import { usePolling } from "../../../hooks/usePolling";

interface SharedProps {
  instance: WidgetInstance;
  editing: boolean;
  onRemove: () => void;
  onMoveUp: () => void;
  onMoveDown: () => void;
  onSpanChange: (span: 1 | 2 | 3 | 4) => void;
  onUpdateConfig: (patch: Record<string, any>) => void;
}

interface Coords {
  lat: number;
  lon: number;
  name: string;
  country?: string;
  timezone?: string;
}

interface Current {
  temp: number;
  apparentTemp?: number;
  weatherCode: number;
  windSpeed?: number;
  isDay: boolean;
  high?: number;
  low?: number;
}

const GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search";
const FORECAST_URL = "https://api.open-meteo.com/v1/forecast";

export function WeatherWidget(props: SharedProps) {
  const location = (props.instance.config?.location as string) || "Bengaluru";
  const units = (props.instance.config?.units as "metric" | "imperial") || "metric";
  // Use the browser's precise location by default; falls back to the city.
  const geo = props.instance.config?.geo !== false;

  const [coords, setCoords] = useState<Coords | null>(null);
  const [current, setCurrent] = useState<Current | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Resolve coordinates: precise geolocation when allowed, else geocode city.
  useEffect(() => {
    let cancelled = false;
    setError(null);

    const geocodeCity = async () => {
      try {
        const res = await fetch(
          `${GEOCODE_URL}?name=${encodeURIComponent(location)}&count=1&format=json`,
        );
        const json = await res.json();
        const r = json?.results?.[0];
        if (!r) {
          if (!cancelled) { setCoords(null); setError("Location not found"); }
          return;
        }
        if (!cancelled) {
          setCoords({ lat: r.latitude, lon: r.longitude, name: r.name, country: r.country, timezone: r.timezone });
        }
      } catch (e: any) {
        if (!cancelled) setError(e?.message || "geocoding failed");
      }
    };

    if (geo && typeof navigator !== "undefined" && navigator.geolocation) {
      navigator.geolocation.getCurrentPosition(
        async (pos) => {
          if (cancelled) return;
          const { latitude, longitude } = pos.coords;
          let name = "My location";
          let country: string | undefined;
          try {
            const r = await fetch(
              `https://api.bigdatacloud.net/data/reverse-geocode-client?latitude=${latitude}&longitude=${longitude}&localityLanguage=en`,
            );
            const j = await r.json();
            name = j.city || j.locality || j.principalSubdivision || "My location";
            country = j.countryName;
          } catch {}
          if (!cancelled) setCoords({ lat: latitude, lon: longitude, name, country });
        },
        () => { if (!cancelled) geocodeCity(); },          // denied / unavailable → city
        { timeout: 8000, maximumAge: 600000, enableHighAccuracy: false },
      );
    } else {
      geocodeCity();
    }
    return () => { cancelled = true; };
  }, [location, geo]);

  const tick = async () => {
    if (!coords) return;
    setError(null);
    const tempUnit = units === "imperial" ? "fahrenheit" : "celsius";
    const windUnit = units === "imperial" ? "mph" : "kmh";
    const url =
      `${FORECAST_URL}?latitude=${coords.lat}&longitude=${coords.lon}` +
      `&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m,is_day` +
      `&daily=temperature_2m_max,temperature_2m_min` +
      `&temperature_unit=${tempUnit}&wind_speed_unit=${windUnit}&forecast_days=1`;
    try {
      const res = await fetch(url);
      const json = await res.json();
      const c = json?.current;
      if (!c) {
        setError("No data");
        return;
      }
      setCurrent({
        temp: c.temperature_2m,
        apparentTemp: c.apparent_temperature,
        weatherCode: c.weather_code,
        windSpeed: c.wind_speed_10m,
        isDay: c.is_day === 1,
        high: json?.daily?.temperature_2m_max?.[0],
        low: json?.daily?.temperature_2m_min?.[0],
      });
    } catch (e: any) {
      setError(e?.message || "weather fetch failed");
    }
  };

  // Tick whenever coords change + every 15 minutes.
  useEffect(() => {
    if (coords) tick();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [coords]);
  usePolling(tick, 15 * 60 * 1000);

  const tempUnitSymbol = units === "imperial" ? "°F" : "°C";
  const windUnitSymbol = units === "imperial" ? "mph" : "km/h";

  return (
    <Widget
      {...props}
      icon={<SmallWeatherIcon code={current?.weatherCode ?? 0} isDay={current?.isDay ?? true} />}
      title={coords?.name || location}
      subtitle={coords?.country}
      settings={
        <div className="widget-settings">
          <label className="widget-settings__label" style={{ display: "flex", alignItems: "center", gap: 6, textTransform: "none", letterSpacing: 0 }}>
            <input
              type="checkbox"
              checked={geo}
              onChange={(e) => props.onUpdateConfig({ geo: e.target.checked })}
            />
            Use my location
          </label>
          <label className="widget-settings__label">{geo ? "Fallback city" : "City"}</label>
          <input
            className="widget-settings__input"
            placeholder="City name"
            value={location}
            onChange={(e) => props.onUpdateConfig({ location: e.target.value })}
          />
          <label className="widget-settings__label">Units</label>
          <select
            className="widget-settings__input"
            value={units}
            onChange={(e) => props.onUpdateConfig({ units: e.target.value })}
          >
            <option value="metric">Metric (°C, km/h)</option>
            <option value="imperial">Imperial (°F, mph)</option>
          </select>
          <p className="widget-settings__hint">
            Powered by open-meteo.com — no API key required.
          </p>
        </div>
      }
    >
      <div className="widget-weather">
        {error ? (
          <div className="widget-empty">{error}</div>
        ) : !current ? (
          <div className="widget-empty">Loading…</div>
        ) : (
          <>
            <div className="widget-weather__main">
              <span className="widget-weather__icon">
                <BigWeatherIcon code={current.weatherCode} isDay={current.isDay} />
              </span>
              <span className="widget-weather__temp mono tabular">
                {Math.round(current.temp)}
                <span className="widget-weather__unit">{tempUnitSymbol}</span>
              </span>
            </div>
            <div className="widget-weather__meta">
              <span className="widget-weather__cond">
                {weatherDescription(current.weatherCode)}
              </span>
              {current.high !== undefined && current.low !== undefined && (
                <span className="widget-weather__hilo mono tabular">
                  H {Math.round(current.high)}° · L {Math.round(current.low)}°
                </span>
              )}
              {current.windSpeed !== undefined && (
                <span className="widget-weather__wind">
                  <Wind size={11} /> {Math.round(current.windSpeed)} {windUnitSymbol}
                </span>
              )}
            </div>
          </>
        )}
      </div>
    </Widget>
  );
}

// ─── Weather code → icon + description ──
// open-meteo WMO codes: https://open-meteo.com/en/docs#api-documentation
function BigWeatherIcon({ code, isDay }: { code: number; isDay: boolean }) {
  const Comp = pickIcon(code, isDay);
  return <Comp size={28} />;
}

function SmallWeatherIcon({ code, isDay }: { code: number; isDay: boolean }) {
  const Comp = pickIcon(code, isDay);
  return <Comp size={14} />;
}

function pickIcon(code: number, isDay: boolean): React.ComponentType<any> {
  if ([0, 1].includes(code)) return isDay ? Sun : Cloud;
  if ([2, 3].includes(code)) return Cloud;
  if ([45, 48].includes(code)) return CloudFog;
  if ([51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82].includes(code)) return CloudRain;
  if ([71, 73, 75, 77, 85, 86].includes(code)) return Snowflake;
  if ([95, 96, 99].includes(code)) return CloudRain;
  return Cloud;
}

function weatherDescription(code: number): string {
  const m: Record<number, string> = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Drizzle",
    55: "Heavy drizzle",
    56: "Freezing drizzle",
    57: "Heavy freezing drizzle",
    61: "Light rain",
    63: "Rain",
    65: "Heavy rain",
    66: "Freezing rain",
    67: "Heavy freezing rain",
    71: "Light snow",
    73: "Snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Light showers",
    81: "Showers",
    82: "Heavy showers",
    85: "Snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with hail",
    99: "Heavy thunderstorm",
  };
  return m[code] ?? "—";
}
