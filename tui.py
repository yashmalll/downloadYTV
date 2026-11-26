import argparse
import curses
import os
import shutil
import subprocess
from collections import deque
from pathlib import Path

from download import DEFAULT_OUTPUT_DIR, download_videos, prepare_output_dir, youtube_url


def clipboard_text():
    commands = []
    if os.environ.get("WAYLAND_DISPLAY"):
        commands.append(["wl-paste", "--no-newline"])
    if os.environ.get("DISPLAY"):
        commands.extend([["xclip", "-selection", "clipboard", "-o"], ["xsel", "--clipboard", "--output"]])

    commands = [command for command in commands if shutil.which(command[0])]
    if not commands:
        raise OSError("Для F3 нужен wl-paste (Wayland) или xclip/xsel (X11).")
    for command in commands:
        try:
            result = subprocess.run(
                command, stdin=subprocess.DEVNULL, capture_output=True,
                encoding="utf-8", errors="replace", timeout=2, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0:
            return result.stdout
    raise OSError("Не удалось прочитать текст из буфера обмена.")


def draw_line(screen, row, value, style=0, *, fill=False):
    _, width = screen.getmaxyx()
    value = "".join(char if char.isprintable() else "?" for char in value)
    if fill:
        screen.hline(row, 1, " ", width - 2, style)
    try:
        screen.addnstr(row, 1, value, width - 2, style)
    except curses.error:
        # Wide characters can reach the right edge before the limit.
        pass


def cursor_visible(visible):
    try:
        curses.curs_set(int(visible))
    except curses.error:
        pass


def folder_entries(directory):
    entries = []
    if directory.parent != directory:
        entries.append(("../  На уровень выше", directory.parent))
    try:
        folders = sorted(
            (item for item in directory.iterdir() if item.is_dir()),
            key=lambda item: (item.name.casefold(), item.name),
        )
    except OSError as error:
        return entries, f"Не удалось открыть папку. {error.strerror or error}"
    entries.extend((f"{item.name}/", item) for item in folders)
    return entries, "" if folders else "Вложенных папок нет."


class DownloaderScreen:
    def __init__(self, screen, output_dir: Path):
        self.screen = screen
        self.fields = [str(output_dir), ""]
        self.focus = 1
        self.cursor = 0
        self.urls = []
        self.selected = 0
        self.log = deque(maxlen=200)
        self.status = "F3 добавит список из буфера обмена."
        self.result = 0
        self.accent = curses.A_BOLD
        self.banner = curses.A_REVERSE | curses.A_BOLD
        if curses.has_colors():
            try:
                curses.use_default_colors()
                curses.init_pair(1, curses.COLOR_CYAN, -1)
                curses.init_pair(2, curses.COLOR_BLACK, curses.COLOR_CYAN)
            except curses.error:
                pass
            else:
                self.accent |= curses.color_pair(1)
                self.banner = curses.A_BOLD | curses.color_pair(2)

    def draw(self):
        screen = self.screen
        height, width = screen.getmaxyx()
        screen.erase()
        if height < 15 or width < 48:
            if height > 1 and width > 2:
                draw_line(screen, 0, "Увеличьте окно до 48 × 15.")
            screen.refresh()
            return

        draw_line(screen, 0, "  downloadYTV  /  Загрузка видео", self.banner, fill=True)
        draw_line(screen, 2, "Папка сохранения  ·  F2 Обзор", self.accent)
        draw_line(screen, 4, "Ссылки  ·  по одной на строку, затем Enter", self.accent)
        for field, row in enumerate((3, 5)):
            active = self.focus == field
            start = max(0, self.cursor - (width - 5)) if active else 0
            placeholder = "downloads/" if field == 0 else "https://youtu.be/…"
            value = self.fields[field][start:]
            style = curses.A_REVERSE if active else (curses.A_NORMAL if value else curses.A_DIM)
            draw_line(screen, row, value or placeholder, style, fill=active)

        queue_rows = min(5, max(1, (height - 13) // 2))
        draw_line(screen, 7, f"Очередь ({len(self.urls)})", self.accent)
        start = max(0, self.selected - queue_rows + 1)
        if not self.urls:
            draw_line(screen, 8, "Добавьте ссылки, чтобы начать.", curses.A_DIM)
        for index, url in enumerate(self.urls[start:start + queue_rows], start):
            active = self.focus == 2 and index == self.selected
            draw_line(screen, 8 + index - start, f"{index + 1}. {url}",
                      curses.A_REVERSE if active else curses.A_NORMAL, fill=active)

        log_title = 8 + queue_rows
        draw_line(screen, log_title, "Журнал загрузки", self.accent)
        visible_log = height - log_title - 4
        if not self.log:
            draw_line(screen, log_title + 1, "Здесь появится ход загрузки.", curses.A_DIM)
        for row, message in enumerate(list(self.log)[-visible_log:], log_title + 1):
            draw_line(screen, row, message)

        draw_line(screen, height - 3, self.status, curses.A_BOLD)
        draw_line(screen, height - 2, "F2 Обзор  F3 Вставить  F5 Скачать  Esc Выход", self.banner, fill=True)
        hint = "↑↓ Выбор   Delete Удалить" if self.focus == 2 else "Ctrl+U Очистить поле"
        draw_line(screen, height - 1, f"Tab Перейти  ·  {hint}", curses.A_DIM)
        cursor_visible(self.focus < 2)
        if self.focus < 2:
            screen.move((3, 5)[self.focus], 1 + min(self.cursor, width - 5))
        screen.refresh()

    def browse(self):
        path = self.fields[0] or str(DEFAULT_OUTPUT_DIR)
        try:
            directory = Path(path).expanduser().absolute()
            while not directory.is_dir() and directory != directory.parent:
                directory = directory.parent
        except (OSError, RuntimeError, ValueError):
            directory = Path.cwd()

        selected = 0
        entries, status = folder_entries(directory)
        cursor_visible(False)
        while True:
            screen = self.screen
            height, width = screen.getmaxyx()
            screen.erase()
            rows = max(1, height - 6)
            if height >= 8 and width >= 32:
                draw_line(screen, 0, "  Выбор папки сохранения", self.banner, fill=True)
                draw_line(screen, 2, str(directory), self.accent)
                start = max(0, selected - rows + 1)
                for index, (label, _) in enumerate(entries[start:start + rows], start):
                    active = index == selected
                    draw_line(screen, 3 + index - start, label,
                              curses.A_REVERSE if active else curses.A_NORMAL, fill=active)
                draw_line(screen, height - 3, status, curses.A_DIM)
                draw_line(screen, height - 2, "↑↓ Выбор   Enter Открыть папку")
                draw_line(screen, height - 1, "F2 Выбрать текущую   Esc Назад", self.banner, fill=True)
            elif height > 1 and width > 2:
                draw_line(screen, 0, "Увеличьте окно до 32 × 8.")
            screen.refresh()

            key = screen.get_wch()
            if key == "\x1b":
                return
            if key == curses.KEY_F2:
                if not directory.is_dir():
                    status = "Папка больше недоступна."
                    continue
                self.fields[0] = str(directory)
                self.focus = 0
                self.cursor = len(self.fields[0])
                self.status = "Папка сохранения выбрана."
                return
            if key == curses.KEY_UP:
                selected = max(0, selected - 1)
            elif key == curses.KEY_DOWN and entries:
                selected = min(len(entries) - 1, selected + 1)
            elif key in ("\n", "\r", curses.KEY_ENTER) and entries:
                directory = entries[selected][1]
                entries, status = folder_entries(directory)
                selected = 0

    def add_urls(self, text):
        invalid = 0
        added = 0
        for line in text.splitlines():
            value = line.strip()
            if not value:
                continue
            try:
                url = youtube_url(value)
            except argparse.ArgumentTypeError:
                invalid += 1
                continue
            if url not in self.urls:
                self.urls.append(url)
                added += 1
        self.status = f"Добавлено: {added}. В очереди: {len(self.urls)}."
        if invalid:
            self.status += f" Некорректных строк: {invalid}."

    def add_input(self):
        if not self.fields[1].strip():
            return
        self.add_urls(self.fields[1])
        self.fields[1] = ""
        if self.focus == 1:
            self.cursor = 0

    def paste_urls(self):
        try:
            text = clipboard_text()
        except OSError as error:
            self.status = str(error)
            return
        if text.strip():
            self.add_urls(text)
        else:
            self.status = "Буфер обмена пуст."

    def write_log(self, message, **_options):
        self.log.append("".join(char for char in message if char.isprintable()))
        self.draw()

    def run_command(self, command):
        command = [command[0], "--newline", "--color", "never", *command[1:]]
        with subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
        ) as process:
            try:
                for message in process.stdout:
                    self.write_log(message.rstrip())
                return process.wait()
            finally:
                if process.poll() is None:
                    process.terminate()

    def download(self):
        self.add_input()
        if not self.urls:
            self.status = "Добавьте хотя бы одну ссылку."
            return

        self.log.clear()
        try:
            path = self.fields[0]
            output_dir = prepare_output_dir(Path(path) if path else DEFAULT_OUTPUT_DIR)
            self.status = "Загрузка. Ctrl+C — прервать."
            self.result = download_videos(
                self.urls, output_dir, emit=self.write_log, run=self.run_command,
            )
            self.status = "Загрузка завершена." if self.result == 0 else "Загрузка завершена с ошибками."
        except (OSError, RuntimeError, ValueError) as error:
            self.result = 1
            self.status = str(error)
        except KeyboardInterrupt:
            self.result = 130
            self.status = "Загрузка прервана."
        curses.flushinp()

    def edit(self, key):
        value = self.fields[self.focus]
        if key == curses.KEY_LEFT:
            self.cursor = max(0, self.cursor - 1)
        elif key == curses.KEY_RIGHT:
            self.cursor = min(len(value), self.cursor + 1)
        elif key == curses.KEY_HOME:
            self.cursor = 0
        elif key == curses.KEY_END:
            self.cursor = len(value)
        elif key in (curses.KEY_BACKSPACE, "\x7f", "\b"):
            if self.cursor:
                self.fields[self.focus] = value[:self.cursor - 1] + value[self.cursor:]
                self.cursor -= 1
        elif key == curses.KEY_DC:
            self.fields[self.focus] = value[:self.cursor] + value[self.cursor + 1:]
        elif key == "\x15":
            self.fields[self.focus] = ""
            self.cursor = 0
        elif isinstance(key, str) and key.isprintable():
            self.fields[self.focus] = value[:self.cursor] + key + value[self.cursor:]
            self.cursor += 1

    def run(self):
        while True:
            self.draw()
            key = self.screen.get_wch()
            if key == "\x1b":
                return self.result
            if key in ("\t", curses.KEY_BTAB):
                self.focus = (self.focus + (1 if key == "\t" else -1)) % 3
                if self.focus < 2:
                    self.cursor = len(self.fields[self.focus])
            elif key == curses.KEY_F2:
                self.browse()
            elif key == curses.KEY_F3:
                self.paste_urls()
            elif key == curses.KEY_F5:
                self.download()
            elif self.focus == 2:
                if key == curses.KEY_UP:
                    self.selected = max(0, self.selected - 1)
                elif key == curses.KEY_DOWN and self.urls:
                    self.selected = min(len(self.urls) - 1, self.selected + 1)
                elif key == curses.KEY_DC and self.urls:
                    self.urls.pop(self.selected)
                    self.selected = min(self.selected, max(0, len(self.urls) - 1))
            elif key in ("\n", "\r", curses.KEY_ENTER):
                if self.focus == 1:
                    self.add_input()
                else:
                    self.focus = 1
                    self.cursor = len(self.fields[1])
            else:
                self.edit(key)


def launch(output_dir: Path) -> int:
    try:
        return curses.wrapper(lambda screen: DownloaderScreen(screen, output_dir).run())
    except curses.error as error:
        raise OSError(f"Не удалось открыть экран терминала. {error}") from error
