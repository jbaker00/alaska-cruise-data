#!/usr/bin/env python3
""""The final <year> cruise schedule is out" push (Alaska Cruise Finder 2.4).

When a season in the published version.json goes from preliminary to final, send ONE
FCM HTTP v1 message to the app's topic. No per-user tokens are stored anywhere.

State (STATE_DIR/schedule_push.json) makes it fire once per year and retry if a send fails:
  seenPreliminary  years we have seen published as preliminary
  sent             years already announced
A year is announced when it is final now, was seen preliminary before, and hasn't been sent.

Identity: its own push-only service account, cruise-push@globalvibes-1a6aa (only
roles/firebasecloudmessaging.admin). Key path from CRUISE_PUSH_SA_JSON, default
~/home-console/secrets/cruise-push-sa.json. Nothing else in the pipeline uses this key, and
the shared firebase-viewer@ account has no FCM rights.

Test without reaching users (never the real topic):
  python3 schedule_push.py --test schedule_final_debug [--year 2027]   # real send, debug topic
  python3 schedule_push.py --dry-run --year 2027                       # print the message only
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

PROJECT_ID = "globalvibes-1a6aa"
SA_JSON = os.environ.get("CRUISE_PUSH_SA_JSON", str(Path.home() / "home-console/secrets/cruise-push-sa.json"))
TOPIC = os.environ.get("FCM_TOPIC", "schedule_final")
REAL_TOPIC = "schedule_final"
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"


def build_message(year: int, topic: str) -> dict:
    return {"message": {
        "topic": topic,
        "notification": {
            "title": f"The final {year} cruise schedule is out",
            "body": f"The Port of Seattle published final {year} dates. "
                    "See if your saved sailings moved.",
        },
        "data": {"type": "schedule_final", "year": str(year)},
        "apns": {"payload": {"aps": {"sound": "default"}}},
    }}


def send(message: dict) -> str:
    """POST to FCM HTTP v1; returns the message name. Raises on failure."""
    import google.auth.transport.requests
    import requests
    from google.oauth2 import service_account

    creds = service_account.Credentials.from_service_account_file(SA_JSON, scopes=[SCOPE])
    creds.refresh(google.auth.transport.requests.Request())
    r = requests.post(f"https://fcm.googleapis.com/v1/projects/{PROJECT_ID}/messages:send",
                      json=message, timeout=30,
                      headers={"Authorization": f"Bearer {creds.token}"})
    if r.status_code != 200:
        raise RuntimeError(f"FCM send failed: HTTP {r.status_code} {r.text[:300]}")
    return r.json()["name"]


def check_and_send(version_path: Path, state_path: Path, dry_run: bool, log, notify) -> list[int]:
    """Called by watcher.py after each run. Returns the years announced (or that would be)."""
    seasons = json.loads(version_path.read_text()).get("seasons", [])
    state = json.loads(state_path.read_text()) if state_path.exists() else {"seenPreliminary": [], "sent": []}
    seen, sent = set(state["seenPreliminary"]), set(state["sent"])
    announced = []

    for s in seasons:
        year = int(s["year"])
        if s.get("preliminary"):
            seen.add(year)
            continue
        if year not in seen or year in sent:
            continue
        msg = build_message(year, TOPIC)
        if dry_run:
            log(f"DRY_RUN — would send schedule push to '{TOPIC}': {json.dumps(msg)}")
            announced.append(year)
            continue
        try:
            name = send(msg)
        except Exception as e:  # don't fail the publish; retry next run
            log(f"schedule push for {year} failed: {e}")
            notify("Schedule push failed", f"{year}: {e} (will retry next run)", "high")
            continue
        sent.add(year)
        announced.append(year)
        log(f"schedule push sent for {year} to '{TOPIC}': {name}")
        notify("Final schedule push sent", f"{year} → topic {TOPIC}")

    if not dry_run:
        state_path.write_text(json.dumps({"seenPreliminary": sorted(seen), "sent": sorted(sent)}, indent=2) + "\n")
    return announced


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--test", metavar="TOPIC", help="send one real message to this test topic")
    ap.add_argument("--dry-run", action="store_true", help="print the message, send nothing")
    ap.add_argument("--year", type=int, default=2027)
    a = ap.parse_args()
    if a.dry_run:
        print(json.dumps(build_message(a.year, a.test or TOPIC), indent=2))
        return 0
    if not a.test:
        ap.error("pass --test TOPIC or --dry-run (the real topic is only sent by watcher.py)")
    if a.test == REAL_TOPIC:
        ap.error(f"refusing to send a test to the real topic '{REAL_TOPIC}'")
    print(send(build_message(a.year, a.test)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
