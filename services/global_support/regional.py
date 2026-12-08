import json
import os
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

from .providers import rank_offers


def fetch_open_meteo_weather(location, enable_open_meteo=None):
    """Fetch real current weather from Open-Meteo when enabled; never fabricate data."""
    enabled = (
        enable_open_meteo
        if enable_open_meteo is not None
        else os.getenv("ENABLE_OPEN_METEO") == "1"
    )
    if not enabled:
        return {
            "status": "unavailable",
            "reason": "Open-Meteo weather is disabled.",
            "evidence": None,
        }
    if not isinstance(location, dict):
        return {
            "status": "unavailable",
            "reason": "Location is not set.",
            "evidence": None,
        }

    from .providers import CITY

    city_key = str(location.get("city") or "").strip().lower()
    row = CITY.get(city_key) if city_key else None
    if row is not None:
        city_name, tz_name, lat, lon = row[0], row[3], row[5], row[6]
    elif location.get("latitude") is not None and location.get("longitude") is not None:
        city_name = str(location.get("city") or "Your Location")
        tz_name = str(location.get("timezone") or "Asia/Kolkata")
        lat = float(location["latitude"])
        lon = float(location["longitude"])
    else:
        return {
            "status": "unavailable",
            "reason": "No coordinates available for weather lookup.",
            "evidence": None,
        }

    try:
        response = httpx.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,precipitation",
                "timezone": tz_name,
            },
            timeout=8,
        )
        response.raise_for_status()
        weather = response.json()["current"]
        temp_c = weather["temperature_2m"]
        precip_mm = weather["precipitation"]
        observed_at = weather["time"]
        return {
            "status": "success",
            "city": city_name,
            "temperature_c": temp_c,
            "precipitation_mm": precip_mm,
            "observed_at": observed_at,
            "timezone": tz_name,
            "source": "Open-Meteo",
            "evidence": f"Open-Meteo · {city_name} · {observed_at} local\n{temp_c} °C, precipitation {precip_mm} mm.",
        }
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return {
            "status": "unavailable",
            "reason": "Weather data is currently unavailable.",
            "evidence": None,
        }


def lookup(operation, query, location, registry_path=None, enable_open_meteo=None):
    path = (
        registry_path if registry_path is not None else os.getenv("PROVIDER_REGISTRY")
    )
    specs = json.loads(Path(path).read_text(encoding="utf-8")) if path else []
    for spec in specs:
        if (
            location["country_iso"] != spec["country"]
            or location["city"] not in spec["cities"]
            or operation not in spec["operations"]
        ):
            continue
        if urlparse(spec["endpoint"]).scheme != "https":
            continue
        token = os.getenv(spec["token_env"])
        if not token:
            continue
        try:
            with httpx.Client(
                transport=httpx.HTTPTransport(retries=1), timeout=8
            ) as client:
                response = client.post(
                    spec["endpoint"],
                    headers={"Authorization": "Bearer " + token},
                    json={
                        "query": query,
                        "operation": operation,
                        "city": location["city"],
                        "currency": location["currency"],
                    },
                )
                response.raise_for_status()
                data = response.json()
            if (
                data["operation"] != operation
                or data["city"] != location["city"]
                or not 0 <= time.time() - data["observed_at"] <= spec["max_age_seconds"]
            ):
                continue
            if operation == "shopping":
                items = rank_offers(
                    data["offers"], location["currency"], data.get("budget")
                )
                return (
                    "\n".join(
                        f"{name} · {location['currency']} {price:.2f}\n{url}"
                        for price, _, name, url in items
                    )
                    or "No eligible offers."
                )
            return (
                f"{spec['name']} · {location['city']}\n" + str(data["summary"])[:3000]
            )
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            continue
    if operation == "weather" and (
        enable_open_meteo
        if enable_open_meteo is not None
        else os.getenv("ENABLE_OPEN_METEO") == "1"
    ):
        result = fetch_open_meteo_weather(location, enable_open_meteo=True)
        if result["status"] == "success":
            return result["evidence"]
        return result["reason"]
    if operation == "transit" and location["city"] == "Toronto":
        return "Toronto local transit routes and schedules (TTC): https://www.ttc.ca/routes-and-schedules\nLive running status is unverified."
    return f"No verified {operation} results are available for {location['city']}."
