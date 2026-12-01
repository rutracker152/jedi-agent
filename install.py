"""Установить переносимый навык Jedi в выбранный каталог. Python 3.9+."""

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile


class InstallError(Exception):
    pass


def linked(info):
    # lstat treats a Windows junction as a directory on some Python versions.
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_reparse_tag", 0) & 0x20000000)


def check_path(path):
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if linked(info):
            raise InstallError(f"Путь содержит ссылку: {part}. Укажите физический путь к каталогу.")
        if part != path and not stat.S_ISDIR(info.st_mode):
            raise InstallError(f"На месте родительского каталога находится файл: {part}")


def source_extra(name):
    return (
        name.startswith(".")
        or name == "__pycache__"
        or name.lower() in {"thumbs.db", "desktop.ini"}
        or name.endswith((".pyc", ".pyo", ".bak", ".tmp", "~"))
    )


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.digest()


def manifest(root, source=False, expected=None):
    """Relative directories (None) and content hashes. Never follow links."""
    entries = {}

    def visit(directory):
        for path in directory.iterdir():
            if source and source_extra(path.name):
                continue
            relative = path.relative_to(root)
            if expected is not None and relative not in expected:
                raise InstallError(f"Дополнительный файл или каталог: {relative}")
            info = path.lstat()
            if linked(info):
                raise InstallError(f"Символьная ссылка или связанная папка внутри навыка: {path}")
            if stat.S_ISDIR(info.st_mode):
                entries[relative] = None
                visit(path)
            elif stat.S_ISREG(info.st_mode):
                entries[relative] = file_digest(path)
            else:
                raise InstallError(f"В каталоге навыка находится специальный файл: {path}")

    visit(root)
    return entries


def validate_entrypoint(root):
    text = (root / "SKILL.md").read_text(encoding="utf-8")
    header, closing, _ = text.partition("\n---\n")
    if not text.startswith("---\n") or not closing or "name: jedi" not in header.splitlines():
        raise InstallError(f"В заголовке {root / 'SKILL.md'} ожидается имя навыка jedi.")


def existing_matches(destination, expected):
    try:
        info = destination.lstat()
    except FileNotFoundError:
        return False
    difference = ""
    if not linked(info) and stat.S_ISDIR(info.st_mode):
        try:
            if manifest(destination, expected=expected) == expected:
                return True
        except InstallError as error:
            difference = f"{error}\n"
    raise InstallError(
        f"Путь уже занят и отличается от пакета: {destination}\n{difference}"
        "Сохраните имеющийся файл или папку под другим именем вне каталога навыков, "
        "повторите команду с освободившимся путём, затем сравните сохранённые правки."
    )


def publish(stage, destination):
    if os.name == "nt":
        # Windows rename fails if any destination already exists.
        stage.rename(destination)
        return
    # POSIX rename can replace an existing empty directory. Claim a fresh one
    # exclusively, then replace just that empty directory in one operation.
    destination.mkdir(mode=0o700)
    try:
        stage.replace(destination)
    except OSError:
        try:
            destination.rmdir()
        except OSError:
            pass  # Preserve anything written there concurrently.
        raise


def install(destination):
    source = Path(__file__).resolve().parent / "skills" / "jedi"
    check_path(source)
    destination = destination.expanduser()
    if destination.name != "jedi" or ".." in destination.parts:
        raise InstallError("Укажите каталог с именем jedi без переходов через '..'.")
    destination = destination.absolute()
    check_path(destination)
    if destination == source or source in destination.parents or destination in source.parents:
        raise InstallError("Выберите место установки отдельно от исходного навыка.")
    expected = manifest(source, source=True)
    if expected.get(Path("SKILL.md")) is None:
        raise InstallError(f"В исходном пакете отсутствует SKILL.md: {source}")
    validate_entrypoint(source)
    if existing_matches(destination, expected):
        return f"Эта версия уже установлена: {destination}"

    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".jedi-install-", dir=destination.parent) as tmp:
        stage = Path(tmp) / "jedi"
        shutil.copytree(
            source,
            stage,
            symlinks=True,
            ignore=lambda _, names: [name for name in names if source_extra(name)],
        )
        if manifest(stage) != expected:
            raise InstallError("Содержимое исходного пакета изменилось во время копирования.")
        try:
            publish(stage, destination)
        except FileExistsError:
            if existing_matches(destination, expected):
                return f"Эта версия уже установлена: {destination}"
            raise
    return f"Установлен навык «Джедай»: {destination}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, metavar="КАТАЛОГ/jedi",
                        help="Новая папка jedi внутри каталога навыков выбранной среды")
    try:
        print(install(parser.parse_args().destination))
    except (InstallError, OSError, RuntimeError, UnicodeError) as error:
        print(f"Установка не выполнена. {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
