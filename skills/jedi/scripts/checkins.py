"""Local delivery gate for an owner-approved private Jedi reminder. Python 3.9+."""

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, time, timezone
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


ROUTINES = ("morning", "weekly")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
APP_ID = 0x4A434831


def fingerprint(value):
    if not value.strip():
        raise ValueError("blank_identifier")
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def zone(name):
    if name in ("UTC", "Etc/UTC"):
        return timezone.utc
    try:
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("unknown_timezone_or_missing_iana_data") from None


def settings(args):
    days = set(args.days.lower().split(","))
    if not days.issubset(DAYS):
        raise ValueError("invalid_days")
    at = datetime.strptime(args.at, "%H:%M").strftime("%H:%M")
    if at != args.at or not 1 <= args.window <= 120:
        raise ValueError("invalid_time_or_window")
    zone(args.tz)
    return (args.tz, ",".join(d for d in DAYS if d in days), at,
            args.window, fingerprint(args.recipient))


def bind(db, owner, configure):
    app_id = db.execute("PRAGMA application_id").fetchone()[0]
    if app_id != APP_ID:
        if not configure or app_id or db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
            raise ValueError("wrong_database")
        db.execute("CREATE TABLE owner (identity TEXT NOT NULL)")
        db.execute("INSERT INTO owner VALUES (?)", (owner,))
        db.execute("""CREATE TABLE routine (
            name TEXT PRIMARY KEY, tz TEXT, days TEXT, at TEXT, mins INTEGER,
            recipient TEXT, version TEXT, paused TEXT)""")
        db.execute("""CREATE TABLE attempt (routine TEXT, day TEXT, ticket TEXT UNIQUE,
            delivered INTEGER DEFAULT 0, PRIMARY KEY (routine, day))""")
        db.execute(f"PRAGMA application_id={APP_ID}")
    if db.execute("SELECT identity FROM owner").fetchone()[0] != owner:
        raise ValueError("owner_mismatch")


def check_slot(row, args, instant):
    if row["version"] != args.version or row["recipient"] != fingerprint(args.recipient):
        return "binding_changed"
    local = instant.astimezone(zone(row["tz"]))
    day = local.date().isoformat()
    if args.scheduled_date != day:
        return "stale_date"
    if row["paused"] in ("always", day):
        return "paused"
    if DAYS[local.weekday()] not in row["days"].split(","):
        return "off_day"
    due = datetime.combine(local.date(), time.fromisoformat(row["at"]), local.tzinfo)
    if due.astimezone(timezone.utc).astimezone(local.tzinfo).time() != due.time():
        return "nonexistent_local_time"
    elapsed = (local.hour - due.hour) * 60 + local.minute - due.minute
    if not 0 <= elapsed < row["mins"]:
        return "outside_window"
    return None


def dispatch(db, args, instant, config):
    if args.command == "receipt":
        result = db.execute("UPDATE attempt SET delivered=1 WHERE ticket=?", (args.ticket,))
        return {"status": "delivered" if result.rowcount else "unknown_ticket"}

    name = args.routine
    if args.command == "configure":
        tz, days, at, mins, recipient = config
        row = db.execute("SELECT * FROM routine WHERE name=?", (name,)).fetchone()
        if row is None:
            db.execute("INSERT INTO routine VALUES (?,?,?,?,?,?,?,NULL)",
                       (name, *config, uuid4().hex))
        elif (row["tz"], row["days"], row["at"], row["mins"], row["recipient"]) != config:
            paused = row["paused"]
            if row["tz"] != tz and paused not in (None, "always"):
                old_day = instant.astimezone(zone(row["tz"])).date().isoformat()
                paused = instant.astimezone(zone(tz)).date().isoformat() if paused == old_day else None
            db.execute("""UPDATE routine SET tz=?, days=?, at=?, mins=?, recipient=?, version=?, paused=?
                          WHERE name=?""", (tz, days, at, mins, recipient, uuid4().hex, paused, name))

    rows = db.execute("SELECT * FROM routine ORDER BY name" if not name else
                      "SELECT * FROM routine WHERE name=?", () if not name else (name,)).fetchall()
    if args.command in ("configure", "status"):
        return {"status": "configured" if rows else "not_configured", "routines": [
            {key: row[key] for key in ("name", "tz", "days", "at", "mins", "version", "paused")}
            for row in rows]}
    if args.command in ("pause", "resume", "stop"):
        for row in rows:
            if args.command == "stop":
                db.execute("DELETE FROM routine WHERE name=?", (row["name"],))
            else:
                paused = None
                if args.command == "pause":
                    paused = "always"
                    if args.today and row["paused"] != "always":
                        paused = instant.astimezone(zone(row["tz"])).date().isoformat()
                db.execute("UPDATE routine SET paused=? WHERE name=?", (paused, row["name"]))
        return {"status": {"pause": "paused", "resume": "resumed", "stop": "stopped"}[args.command],
                "count": len(rows)}

    if not rows:
        return {"status": "silent", "reason": "not_configured"}
    reason = check_slot(rows[0], args, instant)
    if reason:
        return {"status": "silent", "reason": reason}
    day = args.scheduled_date
    previous = db.execute("SELECT delivered FROM attempt WHERE routine=? AND day=?",
                          (name, day)).fetchone()
    if previous:
        return {"status": "silent", "reason": "delivered" if previous[0] else "already_claimed"}
    if args.command == "preview":
        return {"status": "eligible"}
    ticket = uuid4().hex
    db.execute("INSERT INTO attempt(routine,day,ticket) VALUES (?,?,?)", (name, day, ticket))
    return {"status": "send", "ticket": ticket}


def run(args, now=None):
    path = Path(args.db).expanduser()
    if not path.is_absolute():
        raise ValueError("absolute_private_database_path_required")
    path = path.resolve()
    skill = Path(__file__).resolve().parents[1]
    bundle = skill.parents[1] if skill.parent.name == "skills" and (skill.parents[1] / "AGENTS.md").is_file() else skill
    if path == bundle or bundle in path.parents:
        raise ValueError("choose_database_outside_agent")
    owner = fingerprint(args.owner)
    configure = args.command == "configure"
    config = settings(args) if configure else None
    if configure:
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            pass
    elif not path.is_file():
        return {"status": "silent" if args.command in ("preview", "claim") else "not_configured",
                "reason": "database_unavailable"}
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=8)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN" if args.command in ("preview", "status") else "BEGIN IMMEDIATE")
        bind(db, owner, configure)
        result = dispatch(db, args, now or datetime.now(timezone.utc), config)
        db.commit()
        return result


def parser():
    cli = argparse.ArgumentParser(description="Проверить личное расписание перед отправкой.")
    cli.add_argument("--db", required=True, help="Абсолютный путь к отдельной базе подсказок")
    cli.add_argument("--owner", required=True, help="Стабильное локальное имя профиля")
    commands = cli.add_subparsers(dest="command", required=True)
    cfg = commands.add_parser("configure", help="Сохранить согласованное расписание")
    cfg.add_argument("routine", choices=ROUTINES)
    cfg.add_argument("--tz", required=True)
    cfg.add_argument("--days", required=True, help="Например mon,tue,wed,thu,fri")
    cfg.add_argument("--at", required=True, help="Часы и минуты в формате HH:MM")
    cfg.add_argument("--window", type=int, default=15, help="Окно запуска в минутах, 1–120")
    cfg.add_argument("--recipient", required=True, help="Стабильный адрес личного канала без токенов")
    for name in ("status", "pause", "resume", "stop"):
        cmd = commands.add_parser(name)
        cmd.add_argument("routine", choices=ROUTINES, nargs="?")
        if name == "pause":
            cmd.add_argument("--today", action="store_true")
    for name in ("preview", "claim"):
        cmd = commands.add_parser(name)
        cmd.add_argument("routine", choices=ROUTINES)
        cmd.add_argument("--version", required=True)
        cmd.add_argument("--recipient", required=True)
        cmd.add_argument("--scheduled-date", required=True, help="Дата исходного запуска YYYY-MM-DD в зоне расписания")
    commands.add_parser("receipt").add_argument("ticket")
    return cli


if __name__ == "__main__":
    args = parser().parse_args()
    try:
        print(json.dumps(run(args), ensure_ascii=False))
    except (OSError, ValueError, sqlite3.Error) as exc:
        reason = str(exc) if type(exc) is ValueError and str(exc).isidentifier() else "invalid_input_or_storage_unavailable"
        print(json.dumps({"status": "silent" if args.command in ("preview", "claim") else "error",
                          "reason": reason}))
        sys.exit(2)
