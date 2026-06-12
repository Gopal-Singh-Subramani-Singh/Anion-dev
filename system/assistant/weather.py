#!/usr/bin/env python3
"""
assistant/weather.py — Phase ARIA-ACTION: Weather engine

Reads a real weather provider configured at ~/.anion/weather.json or via
``ANION_WEATHER_URL`` env var. Honest "not configured" state if no provider
is set — never fakes weather data.

Provider config (~/.anion/weather.json):

    {
        "provider": "open-meteo",       # built-in, no API key
        "default_location": "Bengaluru",
        "default_lat": 12.9716,
        "default_lon": 77.5946,
        "units": "metric",
        "cache_seconds": 600
    }

Or, for arbitrary HTTP providers:

    {
        "provider": "custom",
        "url": "https://example.com/weather?lat={lat}&lon={lon}",
        "default_lat": 37.7749,
        "default_lon": -122.4194,
        "units": "metric",
        "cache_seconds": 600
    }

Public API
----------
WeatherEngine.get_weather(location, context) -> dict
WeatherEngine.is_configured() -> bool
WeatherEngine.summary_line(weather) -> str   # natural one-liner for voice
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from typing import Any

from assistant.aria_db import anion_home

WEATHER_CONFIG_PATH = os.path.join(anion_home(), "weather.json")


def _load_config() -> dict[str, Any]:
    try:
        with open(WEATHER_CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f) or {}
    except FileNotFoundError:
        return {}
    except Exception:
        return {}


def save_config(cfg: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(WEATHER_CONFIG_PATH), exist_ok=True)
    tmp = WEATHER_CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, WEATHER_CONFIG_PATH)


# Built-in provider: Open-Meteo (free, no API key)
_OPEN_METEO_URL = (
    "https://api.open-meteo.com/v1/forecast"
    "?latitude={lat}&longitude={lon}"
    "&current=temperature_2m,weather_code,relative_humidity_2m,wind_speed_10m"
    "&hourly=precipitation_probability"
    "&temperature_unit={tu}"
    "&wind_speed_unit={wu}"
    "&timezone=auto"
)

_WMO_CODES = {
    0: "clear",
    1: "mostly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "foggy",
    48: "freezing fog",
    51: "light drizzle",
    53: "drizzle",
    55: "heavy drizzle",
    61: "light rain",
    63: "rain",
    65: "heavy rain",
    66: "freezing rain",
    67: "freezing rain",
    71: "light snow",
    73: "snow",
    75: "heavy snow",
    80: "rain showers",
    81: "rain showers",
    82: "heavy rain showers",
    95: "thunderstorm",
    96: "thunderstorm with hail",
    99: "thunderstorm with hail",
}


class WeatherEngine:
    """Honest weather engine — uses real provider or returns 'not configured'."""

    def __init__(self, config: dict[str, Any] | None = None,
                 fetch_url: Any | None = None):
        self._config = config if config is not None else _load_config()
        self._cache: dict[str, Any] = {}
        self._fetcher = fetch_url or self._default_fetch

    # ── Public ──

    def is_configured(self) -> bool:
        cfg = self._config or {}
        if not cfg:
            # Require at least an empty config file or explicit provider to activate
            return False

        provider = cfg.get("provider", "open-meteo").lower()
        if provider in ("open-meteo", "openmeteo"):
            # Open-Meteo can auto-resolve via IP if location is missing
            return True

        if cfg.get("provider") and (cfg.get("default_lat") is not None or cfg.get("default_location")):
            return True
        return False

    def get_weather(
        self,
        location: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cfg = self._config or {}
        if not self.is_configured():
            return self._not_configured()

        provider = (cfg.get("provider") or "open-meteo").lower()
        units = cfg.get("units", "metric")
        lat = cfg.get("default_lat")
        lon = cfg.get("default_lon")
        loc_label = location or cfg.get("default_location", "")

        # If we lack coordinates, try to live-resolve via IP
        if (lat is None or lon is None or not loc_label) and provider in ("open-meteo", "openmeteo"):
            live_loc = self._fetch_live_location()
            lat = lat if lat is not None else live_loc.get("lat")
            lon = lon if lon is not None else live_loc.get("lon")
            loc_label = loc_label or live_loc.get("city", "your area")

        # Fallback if live resolution failed
        if not loc_label:
            loc_label = "your area"

        cache_key = f"{provider}|{lat}|{lon}|{units}|{loc_label}"
        cache_seconds = int(cfg.get("cache_seconds", 600))
        cached = self._cache.get(cache_key)
        now = time.time()
        if cached and (now - cached["_ts"]) < cache_seconds:
            return cached["payload"]

        try:
            if provider in ("open-meteo", "openmeteo"):
                data = self._fetch_open_meteo(lat, lon, units)
                payload = self._format_open_meteo(data, units, loc_label)
            elif provider == "custom":
                url = cfg.get("url", "")
                if not url:
                    return self._not_configured("custom provider missing 'url'")
                resolved = url.format(lat=lat, lon=lon, location=loc_label, units=units)
                data = self._fetcher(resolved)
                payload = {
                    "configured": True,
                    "provider": "custom",
                    "location": loc_label,
                    "raw": data,
                    "summary": data.get("summary") if isinstance(data, dict) else "",
                    "temperature": (data or {}).get("temperature") if isinstance(data, dict) else None,
                    "units": units,
                    "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "source_engine": "weather",
                    "truth": "real",
                }
            else:
                return self._not_configured(f"unknown provider {provider!r}")
        except Exception as exc:
            return {
                "configured": True,
                "provider": provider,
                "location": loc_label,
                "error": str(exc),
                "summary": "Weather is unavailable right now.",
                "source_engine": "weather",
                "truth": "degraded",
                "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }

        self._cache[cache_key] = {"_ts": now, "payload": payload}
        return payload

    @staticmethod
    def summary_line(weather: dict[str, Any]) -> str:
        if not weather or not weather.get("configured"):
            return "Weather isn't configured yet."
        if weather.get("error"):
            return "Weather is unavailable right now."
        temp = weather.get("temperature")
        cond = weather.get("condition") or weather.get("summary") or ""
        loc = weather.get("location", "your area")
        unit = "°F" if weather.get("units") == "imperial" else "°C"
        if temp is None:
            return f"It's {cond} in {loc}." if cond else f"Weather details for {loc}."
        if cond:
            return f"It's {temp:.0f}{unit} and {cond} in {loc}."
        return f"It's {temp:.0f}{unit} in {loc}."

    # ── Internals ──

    def _not_configured(self, reason: str = "") -> dict[str, Any]:
        return {
            "configured": False,
            "provider": "",
            "location": "",
            "summary": "Weather isn't configured yet. Add ~/.anion/weather.json to enable it.",
            "source_engine": "weather",
            "truth": "unavailable",
            "reason": reason,
        }

    def _fetch_live_location(self) -> dict[str, Any]:
        """Attempt to fetch live lat/lon and city using ip-api.com."""
        try:
            req = urllib.request.Request("http://ip-api.com/json/", headers={"User-Agent": "Anion-ARIA/1.0"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data and data.get("status") == "success":
                    return {
                        "lat": data.get("lat"),
                        "lon": data.get("lon"),
                        "city": data.get("city")
                    }
        except Exception:
            pass
        return {}

    def _default_fetch(self, url: str) -> dict[str, Any]:
        req = urllib.request.Request(url, headers={"User-Agent": "Anion-ARIA/1.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _fetch_open_meteo(self, lat: float, lon: float, units: str) -> dict[str, Any]:
        tu = "fahrenheit" if units == "imperial" else "celsius"
        wu = "mph" if units == "imperial" else "kmh"
        url = _OPEN_METEO_URL.format(lat=lat, lon=lon, tu=tu, wu=wu)
        return self._fetcher(url)

    def _format_open_meteo(
        self, data: dict[str, Any], units: str, location_label: str
    ) -> dict[str, Any]:
        cur = (data or {}).get("current", {}) or {}
        code = cur.get("weather_code")
        condition = _WMO_CODES.get(code, "")
        temp = cur.get("temperature_2m")
        wind = cur.get("wind_speed_10m")
        humidity = cur.get("relative_humidity_2m")
        precip_probs = ((data or {}).get("hourly", {}) or {}).get(
            "precipitation_probability", []
        )
        rain_chance = max(precip_probs[:12]) if precip_probs else None
        rain_part = ""
        if rain_chance is not None and rain_chance >= 40:
            rain_part = f"Rain chance {rain_chance}% later today."
        summary_bits = []
        if temp is not None:
            unit = "°F" if units == "imperial" else "°C"
            summary_bits.append(f"{temp:.0f}{unit} and {condition or 'unknown'} in {location_label}")
        if rain_part:
            summary_bits.append(rain_part)
        return {
            "configured": True,
            "provider": "open-meteo",
            "location": location_label,
            "temperature": temp,
            "condition": condition,
            "wind_speed": wind,
            "humidity": humidity,
            "rain_chance_pct": rain_chance,
            "summary": ". ".join(summary_bits) + ("." if summary_bits else ""),
            "units": units,
            "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "source_engine": "weather",
            "truth": "real",
        }
