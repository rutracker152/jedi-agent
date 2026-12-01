"""Личные списки «Джедая». Python 3.9+, стандартная библиотека."""

import argparse
from contextlib import closing
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys
import uuid


KINDS = ("inbox", "action", "project", "wait", "idea", "reference")
DATE_FIELDS = ("due", "desired", "check_on")
APP_ID = 0x4A444931
VERSION = 1


def iso_day(value):
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("Укажите календарную дату в формате YYYY-MM-DD.")


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path, help="Абсолютный путь к личной базе SQLite")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="Подготовить базу в существующей личной папке")
    capture = commands.add_parser("capture", help="Сохранить исходный текст во входящие")
    capture.add_argument("--op", required=True, help="Уникальный ключ этого запроса, тот же при повторе")
    body = capture.add_mutually_exclusive_group(required=True)
    body.add_argument("--text", help="Исходный текст")
    body.add_argument("--stdin", action="store_true", help="Прочитать исходный текст до конца из UTF-8 stdin")
    listing = commands.add_parser("list", help="Прочитать список")
    listing.add_argument("--status", choices=("open", "done", "all"), default="open")
    listing.add_argument("--kind", choices=KINDS)
    listing.add_argument("--project", help="Только непосредственные записи указанного проекта (ID)")
    commands.add_parser("show", help="Прочитать актуальную запись").add_argument("id")
    editing = commands.add_parser("update", help="Разобрать входящее или изменить указанные поля")
    editing.add_argument("--kind", choices=KINDS)
    editing.add_argument("--title", help="Новая формулировка, исходный текст сохранится")
    editing.add_argument("--project", help="ID родительского проекта")
    editing.add_argument("--due", type=iso_day, help="Дата обязательства")
    editing.add_argument("--desired", type=iso_day, help="Желаемая дата")
    editing.add_argument("--check", dest="check_on", type=iso_day, help="Дата следующей проверки")
    editing.add_argument("--clear", action="append", choices=("project", "due", "desired", "check"),
                         default=[], help="Очистить одно поле; флаг можно повторить")
    complete = commands.add_parser("complete", help="Отметить запись завершённой")
    reopen = commands.add_parser("reopen", help="Вернуть завершённую запись в работу")
    for command in (editing, complete, reopen):
        command.add_argument("id")
        command.add_argument("--rev", type=int, required=True, help="Версия из последнего чтения")
    return parser.parse_args()


def connect(path, command):
    path = path.expanduser()
    if not path.is_absolute():
        raise ValueError("Для --db нужен абсолютный путь в личной папке.")
    path = path.resolve()
    skill_dir = Path(__file__).resolve().parents[1]
    package_dir = skill_dir
    if skill_dir.parent.name == "skills" and (skill_dir.parent.parent / "AGENTS.md").is_file():
        package_dir = skill_dir.parent.parent
    if path.is_relative_to(package_dir):
        raise ValueError("Поместите базу за пределами установленного пакета.")
    if command == "init":
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
    elif not path.is_file():
        raise ValueError("База не найдена. Проверьте путь или выберите личную папку и вызовите init.")
    mode = "ro" if command in ("list", "show") else "rw"
    db = sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, isolation_level=None, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def check_schema(db, initialize):
    app_id = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if (app_id, version) == (APP_ID, VERSION):
        return
    if not initialize or (app_id, version) != (0, 0) or db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
        raise ValueError("Файл не распознан как база списков этой версии. Уточните путь.")
    db.execute("""CREATE TABLE items (
        id TEXT PRIMARY KEY, op TEXT NOT NULL UNIQUE, source TEXT NOT NULL, title TEXT NOT NULL,
        kind TEXT NOT NULL, status TEXT NOT NULL, project TEXT REFERENCES items(id),
        due TEXT, desired TEXT, check_on TEXT, rev INTEGER NOT NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    db.execute(f"PRAGMA application_id={APP_ID}")
    db.execute(f"PRAGMA user_version={VERSION}")


def public(row):
    return {column: row[column] for column in row.keys() if column != "op"}


def item(db, item_id):
    row = db.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    if row is None:
        raise ValueError("Запись с таким ID не найдена.")
    return row


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def capture(db, opts):
    existing = db.execute("SELECT * FROM items WHERE op=?", (opts.op,)).fetchone()
    if existing is not None:
        if existing["source"] != opts.text:
            raise ValueError("Этот ключ уже использован с другим текстом. Проверьте исходный запрос.")
        return public(existing)
    item_id = str(uuid.uuid4())
    stamp = now()
    db.execute("""INSERT INTO items (id, op, source, title, kind, status, rev, created_at, updated_at)
                  VALUES (?, ?, ?, ?, 'inbox', 'open', 1, ?, ?)""",
               (item_id, opts.op, opts.text, opts.text, stamp, stamp))
    return public(item(db, item_id))


def list_items(db, opts):
    filters = {"status": None if opts.status == "all" else opts.status,
               "kind": opts.kind, "project": opts.project}
    where = {key: value for key, value in filters.items() if value is not None}
    sql = "SELECT * FROM items"
    if where:
        sql += " WHERE " + " AND ".join(key + "=?" for key in where)
    return [public(row) for row in db.execute(sql + " ORDER BY rowid", tuple(where.values()))]


def fields_for(opts):
    if opts.command != "update":
        return {"status": "done" if opts.command == "complete" else "open"}
    fields = {name: getattr(opts, name) for name in ("kind", "title", "project", *DATE_FIELDS)
              if getattr(opts, name) is not None}
    for name in dict.fromkeys(opts.clear):
        column = "check_on" if name == "check" else name
        if column in fields:
            raise ValueError("Поле нельзя одновременно очистить и заполнить.")
        fields[column] = None
    if not fields:
        raise ValueError("Укажите хотя бы одно изменение.")
    if "title" in fields and not fields["title"].strip():
        raise ValueError("Формулировка пуста.")
    return fields


def check_relationships(db, row, fields):
    proposed = dict(row)
    proposed.update(fields)
    if proposed["project"] is not None and (proposed["status"] == "open" or "project" in fields):
        parent = item(db, proposed["project"])
        if parent["kind"] != "project" or parent["status"] != "open":
            raise ValueError("Выберите открытый родительский проект.")
    if fields.get("project") is not None:
        ancestors = db.execute("""WITH RECURSIVE parents(id) AS (
            SELECT ? UNION SELECT i.project FROM items i JOIN parents p ON p.id=i.id
            WHERE i.project IS NOT NULL)
            SELECT 1 FROM parents WHERE id=?""", (fields["project"], row["id"])).fetchone()
        if ancestors:
            raise ValueError("Проекты образуют цикл. Выберите другого родителя.")
    if row["kind"] == "project":
        if proposed["kind"] != "project" and db.execute(
                "SELECT 1 FROM items WHERE project=? LIMIT 1", (row["id"],)).fetchone():
            raise ValueError("В проекте есть записи. Сначала разберите их принадлежность.")
        if proposed["status"] == "done" and db.execute(
                "SELECT 1 FROM items WHERE project=? AND status='open' LIMIT 1", (row["id"],)).fetchone():
            raise ValueError("В проекте остались открытые записи. Сначала разберите их.")


def edit(db, opts):
    row = item(db, opts.id)
    if row["rev"] != opts.rev:
        raise ValueError(f"Конфликт версии. Текущая версия {row['rev']}. Перечитайте запись через show.")
    fields = fields_for(opts)
    check_relationships(db, row, fields)
    if any(value != row[key] for key, value in fields.items()):
        updates = ", ".join(key + "=?" for key in fields)
        db.execute(f"UPDATE items SET {updates}, rev=rev+1, updated_at=? WHERE id=?",
                   (*fields.values(), now(), opts.id))
    return public(item(db, opts.id))


def main():
    opts = arguments()
    if opts.command == "capture":
        if opts.stdin:
            opts.text = sys.stdin.buffer.read().decode("utf-8-sig")
        if not opts.text.strip() or not opts.op.strip():
            raise ValueError("Для записи нужны исходный текст и непустой ключ запроса.")
    with closing(connect(opts.db, opts.command)) as db:
        db.execute("BEGIN" if opts.command in ("list", "show") else "BEGIN IMMEDIATE")
        check_schema(db, opts.command == "init")
        if opts.command == "init":
            result = {"ready": True, "version": VERSION}
        elif opts.command == "capture":
            result = capture(db, opts)
        elif opts.command == "list":
            result = list_items(db, opts)
        elif opts.command == "show":
            result = public(item(db, opts.id))
        else:
            result = edit(db, opts)
        db.commit()
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        main()
    except (OSError, ValueError, sqlite3.Error) as exc:
        sys.exit(str(exc))
