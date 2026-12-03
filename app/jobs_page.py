"""Вкладка «Запуск»: стадии st1 → st2 → st4 для отмеченных записей — в фоновых процессах, с ходом работы.

Слева — записи таблицы с флажками: готова ли запись (как на «Записях»), есть ли результаты st1, st2, st4,
и «Ход» — что сейчас делается с записью (последняя строка хода работы, «st1 ✓», ошибка). Вверху — какие
стадии запускать (идут по порядку: st2 берёт результат st1, st4 — результат st2) и сколько записей считать
одновременно (по процессу на запись). «Запустить» — обработка в фоне, окно не подвисает; «Остановить» —
остановить всё сразу (прерванная стадия может оставить неполные файлы — её стоит запустить заново).
Ошибка в одной записи останавливает только её цепочку. Внизу — общий лог (то, что скрипты пишут в консоль).
Флажки — как выделение в проводнике (CheckPainter, он же — в списке экспериментов «Обработки результатов»):
щелчок по строке ставит или снимает флажок, протянуть с зажатой левой кнопкой — так же меняются все строки
по пути, Shift+щелчок — все строки от прошлого щелчка; кнопки «Отметить все / готовые», «Снять отметки».

Считается то же и так же, что скриптами main/ (те же функции process_record, lib/common/jobs.py), с
настройками и таблицей из файлов: если есть несохранённые правки, окно предложит сохранить их перед запуском.
Записи без диапазона кадров пропускаются.
"""

import os
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QHBoxLayout, QHeaderView, QLabel, QListWidget, QMessageBox,
                               QPlainTextEdit, QPushButton, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from app.records_page import RESULT_FILES, RecordsPage
from lib.common.jobs import STAGES, Job, JobRunner

POLL_MS = 200  # как часто забирать сообщения процессов
LOG_LINES = 20000  # столько последних строк держит общий лог
COLUMNS = ["Запись", "Готова", *RESULT_FILES, "Ход"]


class CheckPainter(QObject):
    """Флажки в списке или таблице — как выделение в проводнике: щелчок по строке (не только по квадратику)
    ставит или снимает флажок; если провести с зажатой левой кнопкой — так же меняются все строки по пути;
    Shift+щелчок — все строки от прошлого щелчка до этого. view — QListWidget или QTableWidget (флажок —
    в первой колонке); changed — что вызвать после изменения (None — ничего)."""

    def __init__(self, view: QAbstractItemView, changed: Callable[[], None] | None = None) -> None:
        super().__init__(view)
        self.view, self.changed = view, changed
        self.state: Qt.CheckState | None = None  # что ставится, пока кнопка зажата
        self.last: int | None = None  # строка прошлого щелчка
        view.viewport().installEventFilter(self)

    def _item(self, row: int):
        """Элемент с флажком строки row."""
        return self.view.item(row) if isinstance(self.view, QListWidget) else self.view.item(row, 0)

    def _set(self, rows: range | list[int]) -> None:
        """Поставить флажкам строк rows состояние self.state."""
        for row in rows:
            item = self._item(row)
            if item is not None and item.checkState() != self.state:
                item.setCheckState(self.state)
        if self.changed is not None:
            self.changed()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Мышь над списком: нажатие, протягивание, отпускание (двойной щелчок — не правка ячейки)."""
        kind = event.type()
        if kind == QEvent.Type.MouseButtonDblClick:
            return True
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            row = self.view.indexAt(event.position().toPoint()).row()
            if row < 0 or self._item(row) is None:
                return False
            checked = self._item(row).checkState() == Qt.CheckState.Checked
            self.state = Qt.CheckState.Unchecked if checked else Qt.CheckState.Checked
            shift = event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            self._set(range(min(self.last, row), max(self.last, row) + 1) if shift and self.last is not None
                      else [row])
            self.last = row
            return True
        if kind == QEvent.Type.MouseMove and self.state is not None:
            row = self.view.indexAt(event.position().toPoint()).row()
            if row >= 0:
                self._set([row])
            return True
        if kind == QEvent.Type.MouseButtonRelease:
            self.state = None
        return False


class JobsPage(QWidget):
    """Вкладка «Запуск». records — вкладка «Записи» (таблица, настройки, отметки результатов);
    save — сохранить правки таблицы и настроек (True — сохранено); workers — сколько записей считать
    одновременно по умолчанию (все ядра, кроме одного)."""

    finished = Signal()  # обработка закончилась — обновить отметки результатов
    message = Signal(str)  # сообщение для строки состояния

    def __init__(self, records: RecordsPage, save: Callable[[], bool], workers: int | None = None) -> None:
        super().__init__()
        self.records, self.save = records, save
        self.runner: JobRunner | None = None
        self.next_id = 1
        self.rows: dict[int, tuple[str, str, str]] = {}  # номер задания -> ключ записи
        self.keys: list[tuple[str, str, str]] = []
        self.row_indices: dict[tuple[str, str, str], int] = {}
        self.counts = {"done": 0, "error": 0, "stopped": 0, "total": 0}

        self.stage_boxes = {stage: QCheckBox(stage) for stage in STAGES}
        for box in self.stage_boxes.values():
            box.setChecked(True)
        self.stage_boxes["st1"].setToolTip("капли и PIV на каждом кадре (долго: ~1–2 с на кадр)")
        self.stage_boxes["st2"].setToolTip("траектории по результату st1")
        self.stage_boxes["st4"].setToolTip("средние по областям по результату st2")
        self.workers = QSpinBox()
        self.workers.setRange(1, max(1, os.cpu_count() or 1))
        self.workers.setValue(workers or max(1, (os.cpu_count() or 2) - 1))
        self.workers.setToolTip("сколько записей считать одновременно (по процессу на запись)")
        self.start_button = QPushButton("Запустить")
        self.start_button.clicked.connect(self.start)
        self.stop_button = QPushButton("Остановить")
        self.stop_button.clicked.connect(self.stop)
        self.stop_button.setEnabled(False)
        self.progress = QLabel()
        top = QHBoxLayout()
        top.addWidget(QLabel("Стадии:"))
        for box in self.stage_boxes.values():
            top.addWidget(box)
        top.addSpacing(20)
        top.addWidget(QLabel("Записей одновременно:"))
        top.addWidget(self.workers)
        top.addSpacing(20)
        top.addWidget(self.start_button)
        top.addWidget(self.stop_button)
        top.addWidget(self.progress, 1)

        self.list = QTableWidget(0, len(COLUMNS))
        self.list.setHorizontalHeaderLabels(COLUMNS)
        self.list.verticalHeader().setVisible(False)
        self.list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.painter = CheckPainter(self.list)
        header = self.list.horizontalHeader()
        for column in range(len(COLUMNS) - 1):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(len(COLUMNS) - 1, QHeaderView.ResizeMode.Stretch)
        mark_all = QPushButton("Отметить все")
        mark_all.clicked.connect(lambda: self._mark(lambda i: True))
        mark_ready = QPushButton("Отметить готовые")
        mark_ready.setToolTip("отметить записи, у которых заданы диапазон кадров, rim и центр")
        mark_ready.clicked.connect(lambda: self._mark(lambda i: self._readiness(i) == "✓"))
        mark_none = QPushButton("Снять отметки")
        mark_none.clicked.connect(lambda: self._mark(lambda i: False))
        marks = QHBoxLayout()
        marks.addWidget(mark_all)
        marks.addWidget(mark_ready)
        marks.addWidget(mark_none)
        marks.addStretch(1)
        upper = QWidget()
        column = QVBoxLayout(upper)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self.list, 1)
        column.addLayout(marks)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(LOG_LINES)
        self.log.setPlaceholderText("Здесь будет ход обработки")
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(upper)
        splitter.addWidget(self.log)
        splitter.setSizes([500, 300])
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(splitter, 1)

        self.timer = QTimer(self)
        self.timer.setInterval(POLL_MS)
        self.timer.timeout.connect(self._poll)
        self.refresh()

    # ------------------------------------------------------------------ список записей

    def _readiness(self, i: int) -> str:
        """Готова ли запись i (как на вкладке «Записи»)."""
        return self.records.readiness(self.records.table.record(i))

    def refresh(self) -> None:
        """Обновить записи, сохраняя флажки и ход обработки по ключу записи."""
        table = self.records.table
        n = len(table) if table is not None else 0
        checked = {self.keys[i] for i in self.checked()}
        statuses = {key: (self.list.item(i, len(COLUMNS) - 1).text(),
                          self.list.item(i, len(COLUMNS) - 1).foreground()) for i, key in enumerate(self.keys)}
        keys = [table.row_key(i) for i in range(n)]
        if keys != self.keys:
            self.painter.last = None
        self.keys = keys
        counts = Counter(keys)
        self.row_indices = {key: i for i, key in enumerate(keys) if counts[key] == 1}
        self.list.setRowCount(n)
        for i in range(n):
            ready = self._readiness(i)
            present = self.records.results_present.get(i, {})
            texts = [table.name(i), ready, *("✓" if present.get(stage) else "" for stage in RESULT_FILES)]
            for column, text in enumerate(texts):
                item = self.list.item(i, column)
                if item is None:
                    item = QTableWidgetItem()
                    self.list.setItem(i, column, item)
                item.setText(text)
                if column > 0:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            name = self.list.item(i, 0)
            name.setFlags(name.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            name.setCheckState(Qt.CheckState.Checked if keys[i] in checked else Qt.CheckState.Unchecked)
            self.list.item(i, 1).setForeground(QBrush(QColor("#1a8f1a" if ready == "✓" else "#808080")))
            text, color = statuses.get(keys[i], ("", QBrush()))
            item = QTableWidgetItem(text)
            item.setForeground(color)
            self.list.setItem(i, len(COLUMNS) - 1, item)

    def _mark(self, condition: Callable[[int], bool]) -> None:
        """Поставить флажки записям, для которых condition(i) истинно, остальным — снять."""
        for i in range(self.list.rowCount()):
            self.list.item(i, 0).setCheckState(Qt.CheckState.Checked if condition(i) else Qt.CheckState.Unchecked)

    def checked(self) -> list[int]:
        """Отмеченные записи (строки таблицы, с 0)."""
        return [i for i in range(self.list.rowCount()) if self.list.item(i, 0).checkState() == Qt.CheckState.Checked]

    def set_checked(self, rows: list[int]) -> None:
        """Отметить записи rows, остальные — снять."""
        self._mark(lambda i: i in rows)

    def _status(self, i: int, text: str, color: str = "#000000") -> None:
        """Колонка «Ход» записи i."""
        if i < 0:
            return
        item = self.list.item(i, len(COLUMNS) - 1)
        item.setText(text)
        item.setForeground(QBrush(QColor(color)))

    # ------------------------------------------------------------------ запуск

    @property
    def running(self) -> bool:
        """Идёт ли обработка."""
        return self.runner is not None and self.runner.busy()

    def start(self) -> None:
        """«Запустить»: отмеченные записи, выбранные стадии — в фоновые процессы."""
        if self.running:
            return
        stages = tuple(stage for stage, box in self.stage_boxes.items() if box.isChecked())
        keys = list(dict.fromkeys(self.keys[i] for i in self.checked()))
        if not stages or not keys:
            self.message.emit("Отметьте записи и стадии")
            return
        if self.records.has_changes or self.records.params.has_changes:
            answer = QMessageBox.question(
                self, "Несохранённые правки", "Обработка идёт с таблицей и настройками из файлов. "
                "Сохранить правки и запустить?", QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Save or not self.save():
                return
        self.refresh()
        files = self.records.params.files
        if "settings" not in files or "thresholds" not in files:
            self.message.emit("Настройки эксперимента не из файлов — запустить нельзя")
            return
        jobs = []
        destinations = set()
        for key in keys:
            i = self.row_indices.get(key)
            if i is None:
                continue
            record = self.records.table.record(i)
            if record is None:
                self._status(i, "пропущена: нет пути записи", "#808080")
                continue
            if "st1" in stages and not record.has_frames:
                self._status(i, "пропущена: нет диапазона кадров для st1", "#808080")
                continue
            destination = record.st1_dir(Path(self.records.settings.OUTPUT_DIR)).resolve()
            if destination in destinations:
                self._status(i, "пропущена: совпадает папка результата", "#808080")
                continue
            destinations.add(destination)
            jobs.append(Job(self.next_id, record, stages, str(files["settings"].path), str(files["thresholds"].path)))
            self.rows[self.next_id] = key
            self.next_id += 1
            self._status(i, "ждёт очереди", "#808080")
        if not jobs:
            self.message.emit("Нет подходящих записей для запуска. Проверьте путь, диапазон кадров и дубликаты.")
            return
        if self.runner is None or self.runner.workers != self.workers.value():
            self.runner = JobRunner(self.workers.value())
        self.counts = {"done": 0, "error": 0, "stopped": 0, "total": len(jobs)}
        try:
            self.runner.submit(jobs)
        except OSError as error:
            for job in jobs:
                self._status(self.row_indices[self.rows[job.id]], "не прочитаны настройки", "#c00000")
            self.message.emit(f"Не удалось прочитать настройки запуска: {error}")
            return
        self.log.appendPlainText(f"=== Запуск: {' → '.join(stages)}, записей {len(jobs)} ===")
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.timer.start()
        self._poll()

    def stop(self) -> None:
        """«Остановить»: всё сразу (ожидающие записи не запустятся, идущие прерываются)."""
        if self.runner is not None:
            self._handle(self.runner.stop())
            self.log.appendPlainText("=== Остановлено ===")
        self._finish()

    def _poll(self) -> None:
        """Таймер: сообщения процессов -> «Ход», лог, счётчики; всё закончилось — итог."""
        if self.runner is None:
            return
        self._handle(self.runner.poll())
        if not self.runner.busy():
            self._finish()

    def _handle(self, messages: list[tuple[int, str, str, str]]) -> None:
        """Разобрать сообщения процессов."""
        for job_id, kind, stage, text in messages:
            i = self.row_indices.get(self.rows[job_id], -1)
            name = self.runner.jobs[job_id].record.name
            if kind == "log":
                self.log.appendPlainText(f"{stage} {text}")
                self._status(i, f"{stage}: {text.split(': ', 1)[-1]}")
            elif kind == "start":
                self._status(i, f"{stage}: начато")
            elif kind == "done":
                self._status(i, f"{stage} ✓", "#1a8f1a")
                if stage == self.runner.jobs[job_id].stages[-1]:
                    self.counts["done"] += 1
            elif kind == "error":
                self._status(i, f"ошибка{' в ' + stage if stage else ''}: {text}", "#c00000")
                self.log.appendPlainText(f"!!! {name}: ошибка{' в ' + stage if stage else ''}: {text}")
                self.counts["error"] += 1
            elif kind == "stopped":
                self._status(i, text, "#c06000")
                self.counts["stopped"] += 1
        c = self.counts
        rest = c["total"] - c["done"] - c["error"] - c["stopped"]
        self.progress.setText(f"готово {c['done']} из {c['total']}" + (f", с ошибкой {c['error']}" if c["error"] else "")
                              + (f", остановлено {c['stopped']}" if c["stopped"] else "")
                              + (f", в работе и в очереди {rest}" if rest else ""))

    def _finish(self) -> None:
        """Обработка закончилась: кнопки, отметки результатов, сообщение."""
        self.timer.stop()
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.records.refresh_results()
        self.refresh()
        self.finished.emit()
        self.message.emit(f"Обработка закончена: {self.progress.text()}")

    def shutdown(self) -> None:
        """Окно закрывается: остановить обработку."""
        self.timer.stop()
        if self.runner is not None and self.runner.busy():
            self.runner.stop()
