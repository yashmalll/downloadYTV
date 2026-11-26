import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
DEFAULT_OUTPUT_DIR = Path("downloads")


def youtube_url(value: str) -> str:
    try:
        url = urlsplit(value)
        host = url.netloc.lower()
        if url.scheme in {"http", "https"} and host in YOUTUBE_HOSTS:
            parts = url.path.strip("/").split("/")
            video_id = ""
            if host == "youtu.be" and len(parts) == 1:
                video_id = parts[0]
            elif host != "youtu.be":
                if parts == ["watch"]:
                    video_id = parse_qs(url.query).get("v", [""])[0]
                elif len(parts) == 2 and parts[0] in {"shorts", "live", "embed"}:
                    video_id = parts[1]
            if re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
                return f"https://www.youtube.com/watch?v={video_id}"
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("укажите полную ссылку на видео YouTube")


def prompt_urls() -> list[str]:
    print("Вставьте ссылки через пробел или по одной на строку. Пустая строка запускает загрузку.")
    urls = []
    while line := input("Ссылки> ").split():
        for value in line:
            try:
                urls.append(youtube_url(value))
            except argparse.ArgumentTypeError as error:
                print(f"{value} — {error}", flush=True)
    return urls


def run_video(command: list[str]) -> int:
    return subprocess.run(command, check=False).returncode


def download_videos(urls: list[str], output_dir: Path, *, emit=print, run=run_video) -> int:
    command = [
        "yt-dlp",
        "--ignore-config",
        "--no-playlist",
        "--paths", str(output_dir),
        "--output", "%(title).150B [%(id)s].%(ext)s",
        "--",
    ]
    failed = []
    exit_code = 0
    for index, url in enumerate(urls, start=1):
        emit(f"[{index}/{len(urls)}] {url}", flush=True)
        result = run([*command, url])
        if result:
            failed.append(url)
            exit_code = result if result > 0 else 128 - result

    emit(f"Успешно обработано {len(urls) - len(failed)} из {len(urls)}. Папка — {output_dir}")
    if failed:
        emit("Ссылки с ошибками:")
        for url in failed:
            emit(url)
    return exit_code


def prepare_output_dir(output_dir: Path) -> Path:
    for program in ("yt-dlp", "ffmpeg"):
        if shutil.which(program) is None:
            raise OSError(f"Установите {program} и добавьте его в PATH.")
    output_dir = output_dir.expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir


def main() -> int:
    parser = argparse.ArgumentParser(description="Скачивает видео с YouTube.")
    parser.add_argument("urls", nargs="*", type=youtube_url, help="ссылки на видео")
    parser.add_argument(
        "-o", "--output-dir", type=Path,
        help="папка для видео (по умолчанию downloads)",
    )
    args = parser.parse_args()

    try:
        if not args.urls and sys.stdin.isatty() and sys.stdout.isatty():
            from tui import launch

            return launch(args.output_dir or DEFAULT_OUTPUT_DIR)

        output_dir = args.output_dir
        if not args.urls and output_dir is None:
            path = input(f"Папка для загрузки [{DEFAULT_OUTPUT_DIR}]> ").strip()
            output_dir = Path(path) if path else DEFAULT_OUTPUT_DIR

        urls = list(dict.fromkeys(args.urls or prompt_urls()))
        if not urls:
            print("Список ссылок пуст.")
            return 0

        output_dir = prepare_output_dir(output_dir or DEFAULT_OUTPUT_DIR)
        return download_videos(urls, output_dir)
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Ошибка. {error}\n")
    except EOFError:
        parser.exit(1, "\nВвод завершён до запуска загрузки.\n")
    except KeyboardInterrupt:
        parser.exit(130, "\nЗагрузка прервана.\n")


if __name__ == "__main__":
    raise SystemExit(main())
