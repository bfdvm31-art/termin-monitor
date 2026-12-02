"""
Prüft, ob bei der Führerscheinstelle Stuttgart ein Termin für
"Umschreibung Ausländischer Führerschein (Drittstaat)" frei ist,
und schickt dann eine Push-Nachricht über ntfy.sh ans Handy.

Aufruf:
  python check_termin.py          -> prüft einmal (für GitHub Actions)
  python check_termin.py --loop   -> prüft dauerhaft alle paar Minuten (für deinen Rechner)
  python check_termin.py --test   -> schickt nur eine Test-Nachricht ans Handy
"""
import json
import os
import random
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from playwright.sync_api import sync_playwright

# ---------- Einstellungen ----------
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")  # kommt aus dem GitHub-Secret
BOOKING_URL = "https://stuttgart.konsentas.de/form/3/?signup_new=1"
SERVICE_PATTERN = re.compile(r"Drittstaat", re.I)
LOOP_MINUTES = 3                     # Abstand zwischen Prüfungen im --loop-Modus
REMIND_AFTER_MIN = 20                # gleichen Termin erst nach X Min. erneut melden
STATE_FILE = Path(__file__).with_name(".last_notified.json")
# -----------------------------------


def notify(title, message, priority=5, tags=("rotating_light",), click=BOOKING_URL):
    if not NTFY_TOPIC:
        raise SystemExit("NTFY_TOPIC fehlt (GitHub-Secret anlegen)")
    body = json.dumps({
        "topic": NTFY_TOPIC, "title": title, "message": message,
        "priority": priority, "tags": list(tags), "click": click,
    }).encode("utf-8")
    req = urllib.request.Request("https://ntfy.sh/", data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=20).read()


def check_once():
    """Gibt (status, info) zurück: status ist 'frei', 'voll' oder 'fehler'."""
    step = "Seite laden"
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(locale="de-DE", viewport={"width": 1280, "height": 900})
        try:
            page.goto(BOOKING_URL, wait_until="domcontentloaded", timeout=60000)

            step = "Abteilung aufklappen"
            toggle = page.locator('[href="#department-9"]').first
            toggle.wait_for(state="attached", timeout=30000)
            checkbox = page.get_by_role("checkbox", name=SERVICE_PATTERN).first
            for _ in range(3):
                if checkbox.count() and checkbox.is_visible():
                    break
                toggle.click(force=True)
                page.wait_for_timeout(1500)

            step = "Leistung Drittstaat anhaken"
            checkbox.wait_for(state="attached", timeout=15000)
            checkbox.scroll_into_view_if_needed(timeout=5000)
            checkbox.click(force=True)
            page.wait_for_timeout(800)

            step = "Weiter klicken"
            with page.expect_response(
                lambda r: "getFirstAvailableTimeslot" in r.url, timeout=45000
            ) as resp_info:
                page.get_by_role("button", name="Weiter").last.click(force=True)

            step = "Antwort lesen"
            data = resp_info.value.json()
            termin = (data.get("data") or {}).get("termin")
            if termin:
                datum = str(termin.get("yeardate", ""))
                uhr = str(termin.get("time", ""))
                if re.fullmatch(r"\d{8}", datum):
                    datum = f"{datum[6:8]}.{datum[4:6]}.{datum[0:4]}"
                return "frei", f"{datum} {uhr}".strip() or "Termin frei"
            return "voll", None
        except Exception as e:  # noqa
            try:
                page.screenshot(path=str(Path(__file__).with_name("fehler_screenshot.png")), full_page=True)
            except Exception:
                pass
            return "fehler", f"bei Schritt '{step}': {e.__class__.__name__}: {str(e).splitlines()[0][:200]}"
        finally:
            browser.close()


def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}


def save_state(s):
    try:
        STATE_FILE.write_text(json.dumps(s))
    except Exception:
        pass


def run_check():
    status, info = check_once()
    now = datetime.now()
    print(f"[{now:%d.%m. %H:%M:%S}] {status} {info or ''}", flush=True)
    state = load_state()

    if status == "frei":
        last = state.get("termin_info"), state.get("termin_time")
        recent = last[1] and now - datetime.fromisoformat(last[1]) < timedelta(minutes=REMIND_AFTER_MIN)
        if not (last[0] == info and recent):
            notify("Führerscheinstelle: Termin frei!",
                   f"Frühester freier Termin: {info}\nSchnell buchen (jede Person einzeln)!")
            state.update(termin_info=info, termin_time=now.isoformat())
    elif status == "voll":
        state.pop("termin_info", None)
        state["fehler_count"] = 0
    else:
        state["fehler_count"] = state.get("fehler_count", 0) + 1
        last_err = state.get("fehler_time")
        # nach 5 Fehlern hintereinander höchstens 1x pro 12 h warnen
        if state["fehler_count"] >= 5 and (
            not last_err or now - datetime.fromisoformat(last_err) > timedelta(hours=12)
        ):
            notify("Termin-Monitor hat ein Problem",
                   f"Die Prüfung klappt gerade nicht: {info}", priority=3, tags=("warning",))
            state["fehler_time"] = now.isoformat()
    save_state(state)


if __name__ == "__main__":
    if "--test" in sys.argv:
        notify("Test: Termin-Monitor", "Wenn du das liest, klappen die Benachrichtigungen 👍",
               priority=3, tags=("white_check_mark",))
        print("Test-Nachricht gesendet.")
    elif "--once" in sys.argv:
        print(check_once())
    elif "--loop" in sys.argv:
        print("Monitor läuft. Fenster offen lassen. Beenden mit Strg+C.")
        while True:
            run_check()
            time.sleep(LOOP_MINUTES * 60 + random.randint(-30, 30))
    else:
        run_check()
