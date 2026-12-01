"""Собрать переносимый ZIP и текст роли в указанном каталоге (Python 3.9+)."""

import argparse
from io import BytesIO
from pathlib import Path
import re
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parent
SKILL = ROOT / "skills" / "jedi"
FILES = (
    "README.md", "LICENSE", "CONTRIBUTING.md", "docs/installation.md", "AGENTS.md", "CLAUDE.md",
    ".claude/agents/jedi.md", "install.py", "build.py", "skills/jedi/LICENSE",
    "skills/jedi/SKILL.md", "skills/jedi/references/method.md", "skills/jedi/references/marathon.md",
    "skills/jedi/references/local-lists.md", "skills/jedi/references/check-ins.md",
    "skills/jedi/scripts/tasks.py", "skills/jedi/scripts/checkins.py",
)


def standalone():
    core = (SKILL / "SKILL.md").read_text(encoding="utf-8").split("\n---\n", 1)[1].strip()
    # An assistant that only received this file can read its embedded sections.
    core = re.sub(r"\[([^\]]+)\]\(references/[^)]+\)", r"\1", core)
    mode = (
        "Это полная текстовая роль для самостоятельного ассистента. Ниже находятся инструкция, "
        "методика и практики марафона. В текстовом режиме доступны диалог и всё, что прислал человек. "
        "Локальные списки требуют установленного пакета с инструментом или явно выбранного "
        "хранилища среды. Для личных подсказок нужен действующий планировщик с приватной доставкой. "
        "Если доступен только текст, выдай карточку для переноса или проведи обзор здесь. "
        "Не обещай записать дело после закрытия чата или написать первым без нужных возможностей."
    )
    notes = (
        "## Правила личных подсказок в другой среде\n\n"
        "До первого фонового запуска согласуй повод, дни, время, часовой пояс, получателя и остановку. "
        "Для паузы и защиты от дублей всем запускам нужен один долговременный источник состояния. "
        "Проверь его до чтения списка. Пропускай неподходящие, просроченные и повторные запуски. "
        "Перед доставкой повторно проверь паузу и право отправить одно сообщение для этого владельца, "
        "режима и местной даты. При неопределённом исходе сверь квитанцию. Если среда не умеет "
        "гарантировать единственную попытку и тихое завершение, помогай в текущем разговоре. "
        "Поддерживай команды «сегодня без подсказок» и «останови подсказки»."
    )
    storage = (
        "## Локальные списки в текстовой роли\n\n"
        "Если дистрибутив со скриптами не установлен, используй разрешённый личный источник "
        "самой среды либо подготовь карточку в чате. Для переноса достаточно исходной мысли, "
        "результата, ближайшего действия или ожидания, связанного проекта и только названных человеком дат. "
        "Прежде чем записать карточку в подключённый список, проверь выбранный аккаунт и повторы. "
        "После записи прочитай фактическую запись. При потере доступа сохрани понятный черновик в ответе."
    )
    parts = [core.replace("# Джедай\n", "# Джедай\n\n" + mode + "\n", 1), storage, notes]
    for name in ("method.md", "marathon.md"):
        parts.append((SKILL / "references" / name).read_text(encoding="utf-8").strip())
    parts.append("## Лицензия собственных текстов реализации\n\n" + (ROOT / "LICENSE").read_text(encoding="utf-8").strip())
    return ("\n\n".join(parts) + "\n").encode("utf-8")


def publish(path, payload):
    if path.exists() and path.read_bytes() == payload:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(payload)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def build(output):
    output.mkdir(parents=True, exist_ok=True)
    text_role = standalone()
    files = {name: (ROOT / name).read_bytes() for name in FILES}
    files["JEDI.md"] = text_role
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for name, body in files.items():
            entry = ZipInfo("jedi-agent/" + name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, body, compress_type=ZIP_DEFLATED)
    with ZipFile(buffer) as archive:
        if archive.testzip() is not None:
            raise ValueError("Ошибка проверки архива")
    publish(output / "jedi-agent.zip", buffer.getvalue())
    publish(output / "JEDI.md", text_role)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path, help="Каталог для jedi-agent.zip и JEDI.md")
    build(cli.parse_args().output)
