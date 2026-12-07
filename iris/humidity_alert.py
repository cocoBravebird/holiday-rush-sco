#!/usr/bin/env python3
"""Evaluate an NWS outdoor humidity forecast and optionally file one SCO issue."""

import argparse
import base64
from datetime import datetime, timedelta, timezone
import getpass
import json
import math
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import warnings


NWS = "https://api.weather.gov"
ISSUES = "/api/SC/scdata/v1/issues"
HOUR = timedelta(hours=1)
UTC = timezone.utc
LOOPBACK = {"127.0.0.1", "::1", "localhost"}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def http_json(opener, url, headers, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = Request(url, headers=headers, data=data)
    try:
        with opener.open(request, timeout=12) as response:
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                return response.status, None
            try:
                return response.status, json.loads(raw) if raw else None
            except (ValueError, UnicodeError):
                return response.status, None
    except HTTPError as error:
        code = error.code
        error.close()
        return code, None
    except (URLError, OSError):
        return 0, None


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("A timestamp with UTC offset is required")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("A timestamp with UTC offset is required")
    return parsed.astimezone(UTC)


def checked_hourly_url(url):
    if not isinstance(url, str):
        raise ValueError("The NWS hourly source URL is missing")
    parsed = urlsplit(url)
    path = r"/gridpoints/[A-Z]{3}/-?\d+,-?\d+/forecast/hourly"
    if (parsed.scheme, parsed.netloc) != ("https", "api.weather.gov") or parsed.query or parsed.fragment:
        raise ValueError("The source must be the official HTTPS NWS hourly endpoint")
    if not re.fullmatch(path, parsed.path):
        raise ValueError("The source must be an NWS hourly grid endpoint")
    return url


def fetch_forecast(opener, points_url):
    headers = {"Accept": "application/geo+json", "User-Agent": "HolidayRushSCO/1.0"}
    code, document = http_json(opener, points_url, headers)
    properties = document.get("properties") if isinstance(document, dict) else None
    if code != 200 or not isinstance(properties, dict):
        raise ValueError(f"NWS points unavailable (HTTP {code})")
    hourly_url = checked_hourly_url(properties.get("forecastHourly"))
    code, document = http_json(opener, hourly_url, headers)
    if code != 200 or not isinstance(document, dict):
        raise ValueError(f"NWS hourly forecast unavailable (HTTP {code})")
    return document, hourly_url


def forecast_observations(document, source_override, site, points_url):
    properties = document.get("properties")
    if isinstance(properties, dict):
        periods = properties.get("periods")
        source = checked_hourly_url(source_override or document.get("@id") or document.get("id"))
        updated = timestamp(properties.get("updateTime") or properties.get("updated"))
        available = timestamp(properties.get("generatedAt"))
        raw_nws = True
    else:
        if document.get("warehouseId") != site or document.get("pointSource") != points_url:
            raise ValueError("The saved preflight forecast belongs to a different site or points request")
        periods = document.get("next24Hours")
        source = checked_hourly_url(document.get("source"))
        updated = timestamp(document.get("providerUpdatedAt"))
        available = max(timestamp(document.get("providerGeneratedAt")), timestamp(document.get("checkedAt")))
        raw_nws = False
    if not isinstance(periods, list):
        raise ValueError("Hourly periods unavailable")
    hours = {}
    for period in periods:
        if not isinstance(period, dict):
            continue
        try:
            start = timestamp(period.get("startTime" if raw_nws else "startsAt"))
            end = timestamp(period.get("endTime" if raw_nws else "endsAt"))
        except ValueError:
            continue
        if end - start != HOUR:
            continue
        if raw_nws:
            measure = period.get("relativeHumidity")
            value = measure.get("value") if isinstance(measure, dict) and measure.get("unitCode") == "wmoUnit:percent" else None
        else:
            value = period.get("relativeHumidityPct")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
            value = None
        if start in hours and hours[start] != value:
            value = None
        hours[start] = value
    return source, updated, available, hours


def evaluate(document, source, site, points_url, now, threshold=80, horizon=24, max_age=12):
    source, updated, available, hours = forecast_observations(document, source, site, points_url)
    common = {"site": site, "weatherSource": source, "pointsSource": points_url,
              "asOf": now.isoformat(), "providerUpdatedAt": updated.isoformat(),
              "forecastAvailableAt": available.isoformat(), "readingScope": "Outdoor forecast"}
    if updated > now or available > now:
        return {**common, "state": "missing_data", "reason": "forecast_not_available_at_evaluation"}
    covered_until = max(hours) + HOUR if hours else None
    if covered_until is not None:
        common["forecastCoverageEndsAt"] = covered_until.isoformat()
    if now - updated > timedelta(hours=max_age) or (covered_until is not None and covered_until <= now):
        return {**common, "state": "stale_forecast"}
    first = now.replace(minute=0, second=0, microsecond=0) + HOUR
    end = now + timedelta(hours=horizon)
    expected = [first + i * HOUR for i in range(horizon) if first + (i + 1) * HOUR <= end]
    for start, following in zip(expected, expected[1:]):
        a, b = hours.get(start), hours.get(following)
        if a is not None and b is not None and min(a, b) >= threshold:
            uid = f"HR-HUM-{site}-{start:%Y%m%dT%H%MZ}"
            return {**common, "state": "risk", "uid": uid, "thresholdPct": threshold,
                    "window": [start.isoformat(), (following + HOUR).isoformat()],
                    "hourlyOutdoorRelativeHumidityPct": [a, b],
                    "peakOutdoorRelativeHumidityPct": max(a, b)}
    missing = sum(hours.get(start) is None for start in expected)
    if missing or len(expected) < 2:
        return {**common, "state": "missing_data", "missingFutureHours": missing}
    return {**common, "state": "no_risk", "checkedFutureHours": len(expected)}


def iris_origin(url):
    parts = urlsplit(url)
    if not parts.hostname or parts.username is not None or parts.password is not None:
        raise ValueError("IRIS requires an origin without credentials")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError("Set the IRIS origin without a path, query or fragment")
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in LOOPBACK):
        raise ValueError("Use HTTPS for IRIS or HTTP on local loopback")
    return parts.scheme + "://" + parts.netloc, parts.hostname


def iris_headers(user):
    if ":" in user or not user:
        raise ValueError("Provide an IRIS username")
    password = os.environ.get("HOLIDAY_RUSH_IRIS_PASSWORD")
    if password is None:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            password = getpass.getpass("IRIS password: ")
    if not password:
        raise ValueError("An IRIS password is required to apply an issue")
    basic = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": "Basic " + basic, "Accept": "application/json", "Content-Type": "application/json"}


def issue_body(risk, replay):
    fields = ("weatherSource", "providerUpdatedAt", "forecastAvailableAt", "window",
              "hourlyOutdoorRelativeHumidityPct", "thresholdPct", "readingScope")
    evidence = {field: risk[field] for field in fields}
    evidence["mode"] = "archived_forecast_replay" if replay else "live_forecast"
    issue_data = json.dumps(evidence, sort_keys=True, separators=(",", ":"))
    if len(issue_data) > 512:
        raise ValueError("The forecast evidence exceeds SCO's issueData limit")
    return {"uid": risk["uid"], "status": "open", "source": "NWS", "severity": 2,
            "urgency": 2, "issueCategory": "WarehouseHumidity",
            "description": f"Outdoor humidity forecast for {risk['site']}",
            "impactedObjectId": risk["site"], "impactedObjectType": "Location",
            "issueData": issue_data}


def collection(payload):
    if isinstance(payload, list):
        return payload, True
    if isinstance(payload, dict):
        for field in ("items", "data", "issues", "results", "records"):
            rows = payload.get(field)
            if isinstance(rows, list):
                paging = payload.get("pagination") or payload.get("paging") or {}
                more = any(payload.get(k) for k in ("next", "nextCursor", "hasMore", "more", "nextPage"))
                if isinstance(paging, dict):
                    more = more or any(paging.get(k) for k in ("next", "nextCursor", "hasMore", "nextPage"))
                total = payload.get("total", payload.get("totalCount"))
                if total is None and isinstance(paging, dict):
                    total = paging.get("total", paging.get("totalCount"))
                return rows, not more and (total is None or total == len(rows))
    return None, False


def find_issue(opener, url, headers, uid):
    code, payload = http_json(opener, url + "/" + quote(uid, safe=""), headers)
    if code == 200 and isinstance(payload, dict):
        row = payload.get("data", payload)
        if isinstance(row, dict) and row.get("uid") == uid:
            return code, row, True
    elif code not in (404, 405, 200):
        return code, None, False
    if (code == 404 and isinstance(payload, dict) and payload.get("Status") == "Error"
            and payload.get("Message") == f"No Issue with uid [{uid}] was found."):
        return code, None, True
    # Also support the native collection readback used by the preflight.
    code, payload = http_json(opener, url, headers)
    rows, complete = collection(payload)
    if code != 200 or rows is None:
        return code, None, False
    matches = [row for row in rows if isinstance(row, dict) and row.get("uid") == uid]
    if len(matches) == 1:
        return code, matches[0], True
    return code, None, complete and not matches


def same_issue(row, body):
    fields = ("uid", "impactedObjectId", "impactedObjectType", "source")
    if any(row.get(field) != body[field] for field in fields):
        return False
    try:
        actual = row.get("issueData")
        actual = json.loads(actual) if isinstance(actual, str) else actual
        expected = json.loads(body["issueData"])
        return (actual["readingScope"] == expected["readingScope"]
                and actual["weatherSource"] == expected["weatherSource"]
                and list(map(timestamp, actual["window"])) == list(map(timestamp, expected["window"])))
    except (ValueError, TypeError, KeyError):
        return False


def apply_issue(opener, origin, headers, body):
    url, uid = origin + ISSUES, body["uid"]
    code, row, read_complete = find_issue(opener, url, headers, uid)
    if row is not None:
        return {"state": "duplicate" if same_issue(row, body) else "conflict", "getHttp": code}
    if not read_complete:
        return {"state": "iris_read_unverified", "getHttp": code}
    post, response = http_json(opener, url, headers, body)
    if post not in (201, 409, 400, 422, 0) and not 500 <= post < 600:
        return {"state": "iris_write_failed", "postHttp": post}
    code, row, _ = find_issue(opener, url, headers, uid)
    if row is None:
        return {"state": "iris_write_unverified", "postHttp": post, "getHttp": code}
    if not same_issue(row, body):
        return {"state": "conflict", "postHttp": post, "getHttp": code}
    if post == 201 and isinstance(response, dict) and response.get("uid") == uid:
        return {"state": "created", "postHttp": post, "getHttp": code}
    return {"state": "verified_present", "postHttp": post, "getHttp": code}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", required=True, help="SCO warehouse location ID")
    parser.add_argument("--lat", type=float, required=True)
    parser.add_argument("--lon", type=float, required=True)
    parser.add_argument("--threshold", type=float, default=80)
    parser.add_argument("--horizon-hours", type=int, default=24)
    parser.add_argument("--max-age-hours", type=float, default=12)
    parser.add_argument("--forecast", type=Path, help="Saved raw hourly JSON or the saved preflight record")
    parser.add_argument("--forecast-url", help="Official hourly URL if raw archived JSON omits it")
    parser.add_argument("--as-of", type=timestamp, help="Evaluation clock for an archived forecast")
    parser.add_argument("--apply", action="store_true", help="Write one issue after checking its UID")
    parser.add_argument("--iris-url", help="Protected IRIS origin")
    parser.add_argument("--iris-user", help="Authorized IRIS username")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", args.site) or not (
            -90 <= args.lat <= 90 and -180 <= args.lon <= 180):
        parser.error("Provide a valid SCO site ID and coordinates")
    if not (0 <= args.threshold <= 100 and 3 <= args.horizon_hours <= 168
            and math.isfinite(args.max_age_hours) and 0 < args.max_age_hours <= 168):
        parser.error("Invalid threshold, horizon or forecast age limit")
    if (args.as_of or args.forecast_url) and not args.forecast:
        parser.error("--as-of and --forecast-url require --forecast")
    if args.apply and (not args.iris_url or not args.iris_user):
        parser.error("--apply requires --iris-url and --iris-user")
    if args.apply:
        try:
            origin, host = iris_origin(args.iris_url)
        except ValueError as error:
            parser.error(str(error))
        if args.as_of and host not in LOOPBACK:
            parser.error("An overridden replay clock can apply issues only to a local test instance")

    points = f"{NWS}/points/{args.lat:.4f},{args.lon:.4f}"
    opener = build_opener(NoRedirect())
    try:
        if args.forecast:
            source = args.forecast_url
            document = json.loads(args.forecast.read_bytes())
            if not isinstance(document, dict):
                raise ValueError("Forecast must be a JSON object")
        else:
            document, source = fetch_forecast(opener, points)
        now = args.as_of or datetime.now(UTC)
        output = evaluate(document, source, args.site, points, now, args.threshold,
                          args.horizon_hours, args.max_age_hours)
    except (OSError, ValueError, UnicodeError) as error:
        reason = str(error) if isinstance(error, ValueError) and not isinstance(error, (json.JSONDecodeError, UnicodeError)) else "Forecast could not be read"
        output = {"state": "missing_data", "reason": reason, "site": args.site}

    output["mode"] = "archived_forecast_replay" if args.forecast else "live_forecast"
    if args.apply and output["state"] == "risk":
        try:
            headers = iris_headers(args.iris_user)
            output["issue"] = apply_issue(opener, origin, headers, issue_body(output, bool(args.forecast)))
        except (ValueError, EOFError, getpass.GetPassWarning):
            output["issue"] = {"state": "iris_credentials_unavailable"}
    print(json.dumps(output, sort_keys=True, ensure_ascii=False, allow_nan=False))
    failed_apply = args.apply and output["state"] == "risk" and output["issue"]["state"] not in {
        "created", "duplicate", "verified_present"}
    return 2 if failed_apply or output["state"] in {"missing_data", "stale_forecast"} else 0


if __name__ == "__main__":
    sys.exit(main())
