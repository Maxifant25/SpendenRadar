"""Public aggregate collection. Individual records are never persisted."""
import datetime as dt
import json
import pathlib
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

UTC = dt.timezone.utc
BERLIN = ZoneInfo("Europe/Berlin")
BASE = "https://api.betterplace.org/de/api_v4/fundraising_events/58100"
PAGE_SIZE = 200
PATH = pathlib.Path("data.json")


def now():
    return dt.datetime.now(UTC)


def parse(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(UTC)


def midnight(day):
    return dt.datetime.combine(dt.date.fromisoformat(day), dt.time(), BERLIN).astimezone(UTC)


def minute(t):
    return t.replace(second=0, microsecond=0)


def get_json(url, deadline):
    for attempt in range(4):
        remaining = deadline - time.monotonic()
        if remaining <= 1:
            raise TimeoutError("Collection time budget exhausted")
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "SpendenRadar/0.5",
                "Accept": "application/json",
                "Cache-Control": "no-cache",
            })
            with urllib.request.urlopen(req, timeout=min(20, remaining)) as resp:
                return json.load(resp)
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            if isinstance(exc, urllib.error.HTTPError) and exc.code not in (408, 425, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524):
                raise
            if attempt == 3:
                raise
            wait = 2 ** (attempt + 1)
            if isinstance(exc, urllib.error.HTTPError):
                try:
                    wait = max(wait, int(exc.headers.get("Retry-After", "0")))
                except (ValueError, TypeError):
                    pass
            if time.monotonic() + wait >= deadline:
                raise TimeoutError("Retry exceeds collection time budget") from exc
            print(f"Retry {attempt+1}/3 in {wait}s: {type(exc).__name__} {getattr(exc, 'code', '')}", flush=True)
            time.sleep(wait)


def nonnegative(x):
    return type(x) is int and x >= 0


def official(fetch, deadline):
    obj = fetch(BASE + ".json", deadline)
    a, c = obj["donated_amount_in_cents"], obj["donations_count"]
    if not nonnegative(a) or not nonnegative(c):
        raise ValueError("Invalid official API values")
    return {"time": now().isoformat(), "cents": a, "count": c, "source": "betterplace API"}, obj.get("closed_at")


def scan(old, full, fetch, deadline, reference=None):
    """Replace overlapping complete days; never add a repeated donation twice."""
    start = now()
    cutoff = None if full else midnight((parse(old["as_of"]).astimezone(BERLIN).date() - dt.timedelta(days=1)).isoformat())
    days, minutes, seen = {}, {}, set()
    prior_count = 0
    if cutoff is not None:
        prev = 0
        for p in old["points"]:
            if midnight(p["day"]) >= cutoff:
                break
            days[p["day"]] = [p["cents"] - prev, p["count"], p["known"]]
            prev = p["cents"]
            prior_count += p["count"]
        for m in old.get("minutes", []):
            if parse(m[0]) < cutoff:
                minutes[m[0]] = m[1:]
        coverage = parse(old["minute_coverage_start"])
        if cutoff < coverage:
            # All dates from cutoff onward are rebuilt.
            coverage = cutoff
    else:
        coverage = None
    target = None
    older_pages = 0
    for page in range(1, 1001):
        obj = fetch(f"{BASE}/opinions.json?per_page={PAGE_SIZE}&page={page}", deadline)
        rows = obj["data"]
        total = obj["total_entries"]
        pages = obj["total_pages"]
        if not nonnegative(total) or not nonnegative(pages) or obj["current_page"] != page or not isinstance(rows, list):
            raise ValueError("Invalid pagination metadata")
        if target is None:
            target = total
        recent = False
        for row in rows:
            ident = row["id"]
            if ident in seen:
                continue
            t = parse(row["created_at"])
            if cutoff is not None and t < cutoff:
                continue
            recent = True
            seen.add(ident)
            amount = row.get("donated_amount_in_cents")
            if amount is not None and not nonnegative(amount):
                raise ValueError("Invalid donation amount")
            day = t.astimezone(BERLIN).date().isoformat()
            for group, key in ((days, day), (minutes, minute(t).isoformat())):
                m = group.setdefault(key, [0, 0, 0])
                m[0] += amount or 0
                m[1] += 1
                m[2] += amount is not None
        older_pages = 0 if recent else older_pages + 1
        if (cutoff is not None and older_pages >= 2 and prior_count + len(seen) == target) or page >= pages:
            break
        if cutoff is not None and older_pages >= 2:
            raise ValueError(f"Incremental count mismatch: {prior_count + len(seen)} vs {target}; full reconciliation needed")
        if not rows:
            raise ValueError("Unexpected empty page")
    else:
        raise ValueError("Pagination limit exceeded")
    records = prior_count + len(seen)
    if records != target:
        raise ValueError(f"Count mismatch: {records} collected vs {target} API at first page")
    cumulative = 0
    points = []
    for day, vals in sorted(days.items()):
        amount, count, known = vals
        if not all(nonnegative(x) for x in vals) or known > count:
            raise ValueError("Implausible daily aggregate")
        cumulative += amount
        points.append({"day": day, "cents": cumulative, "count": count, "known": known})
    if not points or sum(p["count"] for p in points) != records:
        raise ValueError("Invalid aggregate total")
    if reference and reference["count"] == records and cumulative > reference["cents"]:
        raise ValueError("Visible sum exceeds official total at same count")
    if full:
        coverage = midnight(points[0]["day"])
    # The first page may be updated during the request. Only complete minutes
    # before its start are treated as fully observed.
    end = minute(start)
    if coverage is not None:
        by_day = {}
        for k, vals in minutes.items():
            day = parse(k).astimezone(BERLIN).date().isoformat()
            agg = by_day.setdefault(day, [0, 0, 0])
            for i, val in enumerate(vals):
                agg[i] += val
        for day, vals in days.items():
            if midnight(day) >= coverage and by_day.get(day, [0, 0, 0]) != vals:
                raise ValueError("Minute/day aggregate mismatch: " + day)
    if coverage is None or coverage > end:
        raise ValueError("Invalid minute coverage")
    result = {"as_of": start.isoformat(), "records": records, "points": points,
              "minutes": [[k, *v] for k, v in sorted(minutes.items())],
              "minute_coverage_start": coverage.isoformat(),
              "minute_coverage_end": end.isoformat(), "api_records": target,
              "mode": "full" if full else "incremental", "pages": page}
    print(f"{result['mode']}: {records} records, {page} pages, {len(minutes)} minute buckets", flush=True)
    return result


def save(data, path):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
    tmp.replace(path)


def run(data, fetch=get_json, path=PATH):
    deadline = time.monotonic() + 540
    health = data.setdefault("health", {})
    health["attempted_at"] = now().isoformat()
    reference = None
    try:
        reference, closed = official(fetch, deadline)
        data["snapshots"].append(reference)
        data["closed_at"] = closed
        health.pop("official_error", None)
        print(f"Official: {reference['count']} / {reference['cents']} cents", flush=True)
    except Exception as exc:
        health["official_error"] = str(exc)
        print("Official not refreshed:", exc, flush=True)
    save(data, path)
    old = data.get("visible_2026")
    health["visible_attempted_at"] = now().isoformat()
    last_full = health.get("last_full_at")
    last_attempt = health.get("last_full_attempt_at")
    local_today = now().astimezone(BERLIN).date()
    due = (not last_full or parse(last_full).astimezone(BERLIN).date() < local_today)
    allowed = not last_attempt or now() - parse(last_attempt) >= dt.timedelta(hours=6)
    if old:
        try:
            data["visible_2026"] = scan(old, False, fetch, deadline, reference)
            data.pop("visible_error", None)
        except Exception as exc:
            data["visible_error"] = str(exc)
            print("Incremental not refreshed:", exc, flush=True)
        save(data, path)
    if not old or ((due or data.get("visible_error")) and allowed):
        health["last_full_attempt_at"] = now().isoformat()
        try:
            data["visible_2026"] = scan(None, True, fetch, deadline, reference)
            health["last_full_at"] = now().isoformat()
            health.pop("full_error", None)
            data.pop("visible_error", None)
        except Exception as exc:
            health["full_error"] = str(exc)
            if not old or data.get("visible_error"):
                data["visible_error"] = str(exc)
            print("Full reconciliation not refreshed:", exc, flush=True)
    save(data, path)
    # A green Actions run only means publication succeeded; health records
    # the independent API outcomes. Show warnings in the workflow summary.
    import os
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as out:
            out.write("### Data collection\n")
            for label, value in (("Official", health.get("official_error", "OK")),
                                 ("Visible", data.get("visible_error", "OK")),
                                 ("Daily full", health.get("full_error", health.get("last_full_at", "pending")))):
                out.write(f"- {label}: {value}\n")
    for err in (health.get("official_error"), data.get("visible_error"), health.get("full_error")):
        if err:
            print("::warning::Data collection incomplete; last validated data retained", flush=True)


if __name__ == "__main__":
    run(json.loads(PATH.read_text()))
