r"""Сборка Windows: один exe, папки docx и experiments рядом.

После установки PyInstaller: .venv\Scripts\python.exe tools\build_exe.py
С ключом --in-place exe также копируется в корень проекта и использует его эксперименты.
С ключом --include-local-experiments первый запуск сборки копирует все локальные эксперименты.
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
NAME = "DropletProcessing"
MARKDOWN_DOCUMENTS = ("README.md", "METHOD.md", "CODE_GUIDE.md", "QUESTIONS.md")


def copy_documentation(destination: Path) -> None:
    """Скопировать Word, Markdown и иллюстрации в папку документации сборки."""
    shutil.copytree(ROOT / "docx", destination, dirs_exist_ok=True)
    for name in MARKDOWN_DOCUMENTS:
        shutil.copy2(ROOT / name, destination / name)
    shutil.copytree(ROOT / "figures", destination / "figures", dirs_exist_ok=True)


def main() -> None:
    """Собрать приложение и положить рядом документацию и исходный набор экспериментов."""
    parser = argparse.ArgumentParser(description="Сборка приложения Windows в один exe")
    parser.add_argument("--include-local-experiments", action="store_true",
                        help="включить всю папку experiments в отдельную сборку")
    parser.add_argument("--in-place", action="store_true",
                        help="положить exe также в корень проекта для работы с его экспериментами")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("для сборки Windows запустите этот скрипт в Windows")

    target = ROOT / "dist" / (f"{NAME}-local" if args.include_local_experiments else NAME)
    # При переносе файлов Windows сохраняет права доступа. Папка сборки наследует права проекта.
    work = ROOT / f".exe-build-{uuid4().hex}"
    work.mkdir()
    try:
        command = [sys.executable, "-m", "PyInstaller", "--onefile", "--windowed", "--noupx",
                   "--name", NAME, "--exclude-module", "experiments",
                   "--specpath", str(work), "--workpath", str(work / "build"), "--distpath", str(work)]
        # JobRunner открывает эти файлы из main/ через load_module. Hidden import добавляет
        # их зависимости, а add-data сохраняет сами файлы для загрузки в фоновом процессе.
        for script in sorted((ROOT / "main").glob("st*.py")):
            command.extend(["--hidden-import", f"main.{script.stem}", "--add-data", f"{script}:main"])
        command.append(str(ROOT / "app" / "run.py"))
        subprocess.run(command, cwd=ROOT, check=True)

        target.mkdir(parents=True, exist_ok=True)
        source = ROOT / "experiments"
        ignore_cache = shutil.ignore_patterns("__pycache__", "*.pyc")
        if args.include_local_experiments:
            if not (target / "experiments").exists():
                experiments = work / "experiments"
                shutil.copytree(source, experiments, ignore=ignore_cache)
                experiments.rename(target / "experiments")
        else:
            # Архив для Releases собирается заново, даже если в dist есть пользовательские эксперименты.
            bundle = work / NAME
            experiments = bundle / "experiments"
            shutil.copytree(source / "example1", experiments / "example1", ignore=ignore_cache)
            (experiments / "current.py").write_text(
                "from experiments.example1 import settings, thresholds\n", encoding="utf-8")
            copy_documentation(bundle / "docx")
            shutil.copy2(work / f"{NAME}.exe", bundle)
            archive = shutil.make_archive(str(work / f"{NAME}-Windows"), "zip", root_dir=work, base_dir=NAME)
            archive_path = ROOT / "dist" / f"{NAME}-Windows.zip"
            Path(archive).replace(archive_path)
            if not (target / "experiments").exists():
                experiments.rename(target / "experiments")
            print(archive_path)

        copy_documentation(target / "docx")
        executable = target / f"{NAME}.exe"
        if args.in_place:
            shutil.copy2(work / executable.name, ROOT / executable.name)
        (work / executable.name).replace(executable)
    finally:
        shutil.rmtree(work)
    print(executable)


if __name__ == "__main__":
    main()
