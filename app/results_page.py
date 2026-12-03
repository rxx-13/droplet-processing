"""«Результаты»: траектории st2 записи и просмотр одной готовой области st4 во всех записях."""

from pathlib import Path

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from matplotlib.image import imread
from PySide6.QtCore import QSignalBlocker, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)
from scipy.io.matlab import MatReadError

from app.records_page import RESULT_FILES, RecordsPage
from app.st4_results import AreaChoice, AreaPicker, configured_areas, has_current_st4, legacy_areas, load_area, read_summary
from lib.common import files
from lib.st2.tracking import draw_tracks
from lib.st4.areas import draw_area

AREA_COLUMNS = ["x, мм", "y, мм", "vx, м/с", "vy, м/с", "r, мкм"]


def _plot() -> tuple[QWidget, Figure, FigureCanvasQTAgg]:
    """Картинка matplotlib с панелью инструментов (увеличение, сдвиг, сохранить): (виджет, рисунок, холст)."""
    figure = Figure(figsize=(8, 6))
    canvas = FigureCanvasQTAgg(figure)
    widget = QWidget()
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(canvas, 1)
    layout.addWidget(NavigationToolbar2QT(canvas, widget))
    return widget, figure, canvas


def _fill_table(table: QTableWidget, data: np.ndarray) -> None:
    """Вывести сохранённые параметры траекторий с 4 значащими цифрами."""
    table.setRowCount(len(data))
    for r, row in enumerate(data):
        for c, value in enumerate(row):
            item = QTableWidgetItem(f"{value:.4g}")
            item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            table.setItem(r, c, item)


def _table(columns: list[str]) -> QTableWidget:
    """Пустая таблица только для чтения с заголовками columns."""
    table = QTableWidget(0, len(columns))
    table.setHorizontalHeaderLabels(columns)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    return table


class ResultsPage(QWidget):
    """Вкладка «Результаты». records — вкладка «Записи» (таблица, настройки, отметки результатов)."""

    def __init__(self, records: RecordsPage) -> None:
        super().__init__()
        self.records = records
        self.i = -1  # показанная запись (строка таблицы)
        self.record_key: tuple[str, str, str] | None = None
        self.area_summaries = []
        self.area_st2_paths: list[Path | None] = []
        self.area_errors: dict[int, str] = {}
        self.area_choices: set[AreaChoice] = set()
        self.area_settings_error = ""
        self.record_box = QComboBox()
        self.record_box.setMinimumWidth(420)
        self.record_box.currentIndexChanged.connect(lambda _: self.show_record(self.record_box.currentData()))
        top = QHBoxLayout()
        self.folder_buttons = {}
        for stage in RESULT_FILES:
            b = QPushButton(f"Папка {stage}")
            b.setToolTip(f"открыть папку результатов {stage} этой записи")
            b.clicked.connect(lambda checked=False, s=stage: self.open_folder(s))
            top.addWidget(b)
            self.folder_buttons[stage] = b
        refresh = QPushButton("Обновить")
        refresh.setToolTip("перечитать результаты (например, после обработки скриптами main/)")
        refresh.clicked.connect(lambda: self.refresh(self.i, scan=True))
        top.addWidget(refresh)
        top.addStretch(1)

        tracks_widget, self.tracks_figure, self.tracks_canvas = _plot()
        self.tracks_info = QLabel()
        tracks_page = QWidget()
        column = QVBoxLayout(tracks_page)
        column.addWidget(self.record_box, alignment=Qt.AlignmentFlag.AlignLeft)
        column.addWidget(self.tracks_info)
        column.addWidget(tracks_widget, 1)

        self.area_picker = AreaPicker()
        self.area_picker.changed.connect(self._area_selected)
        self.area_records = _table(["Запись", "st4", "Траекторий"])
        self.area_records.verticalHeader().hide()
        header = self.area_records.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.area_records.currentCellChanged.connect(lambda row, *_: self.show_record(row) if row >= 0 else None)
        self.previous_record = QPushButton("← Предыдущая")
        self.next_record = QPushButton("Следующая →")
        self.previous_record.clicked.connect(lambda: self.show_record(self.i - 1))
        self.next_record.clicked.connect(lambda: self.show_record(self.i + 1))
        navigation = QHBoxLayout()
        navigation.addWidget(self.previous_record)
        navigation.addWidget(self.next_record)
        self.area_table = _table(AREA_COLUMNS)
        self.areas_info = QLabel()
        self.areas_info.setWordWrap(True)
        self.area_info = QLabel()
        self.area_info.setWordWrap(True)
        left = QWidget()
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self.area_picker)
        column.addWidget(self.areas_info)
        column.addWidget(self.area_records, 1)
        column.addLayout(navigation)
        column.addWidget(self.area_info)
        column.addWidget(self.area_table, 2)
        area_widget, self.area_figure, self.area_canvas = _plot()
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(area_widget)
        splitter.setSizes([520, 900])

        self.tabs = QTabWidget()
        self.tabs.addTab(tracks_page, "Траектории (st2)")
        self.tabs.addTab(splitter, "Области (st4)")
        self.tabs.currentChanged.connect(lambda _: self.refresh(self.i))
        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs, 1)
        layout.addLayout(top)

    def refresh(self, i: int | None = None, *, scan: bool = False) -> None:
        """Перечитать список записей и результаты; показать запись i (по умолчанию — текущую на «Записях»)."""
        if scan:
            self.records.refresh_results()
        table = self.records.table
        if table is not None and i == self.i and self.record_key is not None:
            i = table.row_for(self.record_key)
        i = self.records.i if i is None or i < 0 else i
        with QSignalBlocker(self.record_box):
            self.record_box.clear()
            for row in range(len(table) if table is not None else 0):
                present = [stage for stage, ok in self.records.results_present.get(row, {}).items() if ok]
                self.record_box.addItem(f"{table.name(row)}   [{', '.join(present) or 'результатов нет'}]", row)
            self.record_box.setCurrentIndex(max(self.record_box.findData(i), 0))
        if self.tabs.currentIndex() == 1:
            self._refresh_areas()
        self.show_record(self.record_box.currentData())

    def _folder(self, stage: str, row: int | None = None) -> Path | None:
        """Папка результатов стадии stage для показанной записи (None — записи нет)."""
        row = self.i if row is None else row
        record = self.records.table.record(row) if self.records.table is not None and row >= 0 else None
        if record is None:
            return None
        return getattr(record, RESULT_FILES[stage][0])(Path(self.records.settings.OUTPUT_DIR))

    def open_folder(self, stage: str) -> None:
        """Открыть папку результатов стадии stage в проводнике."""
        folder = self._folder(stage)
        if folder is None or not folder.is_dir():
            self.records.message.emit(f"Папки результатов {stage} нет: {folder}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def show_record(self, i: int | None) -> None:
        """Показать запись и синхронизировать списки двух вкладок."""
        self.i = -1 if i is None else i
        table = self.records.table
        self.record_key = table.row_key(self.i) if table is not None and 0 <= self.i < len(table) else None
        with QSignalBlocker(self.record_box), QSignalBlocker(self.area_records):
            self.record_box.setCurrentIndex(self.record_box.findData(self.i))
            if 0 <= self.i < self.area_records.rowCount():
                self.area_records.setCurrentCell(self.i, 0)
        for stage, button in self.folder_buttons.items():
            folder = self._folder(stage)
            button.setEnabled(folder is not None and folder.is_dir())
        if self.tabs.currentIndex() == 0:
            self._draw_tracks()
        else:
            self._draw_area()

    def _draw_tracks(self) -> None:
        """Траектории записи (как tracks.png)."""
        self.tracks_figure.clear()
        folder = self._folder("st2")
        path = folder / RESULT_FILES["st2"][1] if folder is not None else None
        if path is None or not path.exists():
            self.tracks_info.setText("Траекторий нет: запустите st2 для этой записи (вкладка «Запуск»)")
        else:
            try:
                tracks = files.load_cell(path, "p_arr")
                minimum = self.records.thresholds.TRACKS_PLOT_MIN_POINTS
                long_tracks = sum(t.shape[0] > minimum for t in tracks)
                draw_tracks(self.tracks_figure.add_subplot(), tracks, minimum)
                self.tracks_info.setText(f"траекторий {len(tracks)}, из них длиннее {minimum} точек — {long_tracks}; {path}")
            except (OSError, TypeError, ValueError, KeyError, IndexError, MatReadError) as error:
                self.tracks_info.setText(f"Не удалось прочитать траектории st2: {error}")
        self.tracks_canvas.draw_idle()

    def _refresh_areas(self) -> None:
        """Найти области во всех записях текущего эксперимента."""
        self.area_summaries = []
        self.area_st2_paths = []
        self.area_errors.clear()
        with QSignalBlocker(self.area_records):
            self.area_records.setRowCount(self.record_box.count())
            for row in range(self.record_box.count()):
                folder = self._folder("st4", row)
                summary = {}
                status = "—"
                if folder is not None and (folder / RESULT_FILES["st4"][1]).is_file():
                    try:
                        summary = read_summary(folder)
                        status = "✓"
                    except (OSError, ValueError) as error:
                        self.area_errors[row] = str(error)
                        status = "Ошибка"
                self.area_summaries.append(summary)
                st2 = self._folder("st2", row)
                path = st2 / RESULT_FILES["st2"][1] if st2 is not None else None
                path = path if path is not None and path.is_file() else None
                self.area_st2_paths.append(path)
                if status == "✓" and path is not None and not has_current_st4(folder, path):
                    status = "st2 новее"
                self.area_records.setItem(row, 0, QTableWidgetItem(self.records.table.name(row)))
                self.area_records.setItem(row, 1, QTableWidgetItem(status))
        self.area_settings_error = ""
        try:
            self.area_choices = configured_areas(self.records.settings)
        except ValueError as error:
            self.area_choices = set()
            self.area_settings_error = str(error)
        if not self.area_choices:
            for row, (summary, path) in enumerate(zip(self.area_summaries, self.area_st2_paths)):
                self.area_choices.update(summary)
                if not summary and path is not None:
                    self.area_choices.update(legacy_areas(self.records.settings, self.records.table.record(row)))
        with QSignalBlocker(self.area_picker):
            self.area_picker.set_areas(self.area_choices)
        self._fill_area_counts()

    def _area_selected(self) -> None:
        """Обновить счётчики и график после выбора другой области."""
        self._fill_area_counts()
        self._draw_area()

    def _fill_area_counts(self) -> None:
        """В списке записей показать число траекторий выбранной области."""
        choice = self.area_picker.choice()
        for row, summary in enumerate(self.area_summaries):
            stat = summary.get(choice)
            st2 = self.area_st2_paths[row]
            stale = self.area_records.item(row, 1).text() == "st2 новее"
            count = (f"{stat[2]:.0f}" if stat is not None and not stale else "по st2" if choice and st2 else "—")
            self.area_records.setItem(row, 2, QTableWidgetItem(count))
        self.area_records.setEnabled(choice is not None)
        fallback = "" if self.area_picker.areas else "В эксперименте нет настроенной сетки или готовых областей st4"
        self.areas_info.setText(self.area_settings_error or fallback)
        self.areas_info.setVisible(bool(self.areas_info.text()))

    def _draw_area(self) -> None:
        """Показать выбранную область текущей записи по результатам st4."""
        choice = self.area_picker.choice()
        self.previous_record.setEnabled(choice is not None and self.i > 0)
        self.next_record.setEnabled(choice is not None and 0 <= self.i < len(self.area_summaries) - 1)
        self.area_table.setRowCount(0)
        self.area_figure.clear()
        if choice is None:
            self.area_info.setText("Выберите нижнюю границу и высоту области" if self.area_picker.areas else "")
        elif 0 <= self.i < len(self.area_summaries):
            try:
                self.area_info.setText(self._show_area(choice))
            except Exception as error:  # неполные или повреждённые результаты записи
                self.area_info.setText(f"Ошибка чтения результатов: {error}")
        else:
            self.area_info.setText("Выберите запись")
        self.area_canvas.draw_idle()

    def _show_area(self, choice: AreaChoice) -> str:
        """Заполнить таблицу, нарисовать область и вернуть пояснение для записи."""
        folder = self._folder("st4")
        record = self.records.table.record(self.i)
        if folder is None or record is None:
            return "У записи нет результатов"
        result = load_area(record, self.records.settings, choice, folder, self.area_st2_paths[self.i],
                           self.area_summaries[self.i], self.area_choices)
        if result is None:
            if self.i in self.area_errors:
                return f"Ошибка чтения st4: {self.area_errors[self.i]}"
            return "Выбранной области нет в st4. Для расчёта нужны траектории st2."
        _fill_table(self.area_table, result.data)
        n = len(result.data)
        self.area_records.item(self.i, 2).setText(str(n))
        if (measurement := result.measurement) is not None:
            thresholds = self.records.thresholds
            top, bottom = self.area_figure.subplots(2, 1)
            draw_area(top, bottom, measurement.tracks, measurement.inside, measurement.means, measurement.area,
                      measurement.scale, record.cx, record.cy,
                      thresholds.AREA_PLOT_ARROW_SCALE, thresholds.AREA_PLOT_Y_LIMITS_MM)
            note = f". Ошибка в st4: {result.warning}" if result.warning else ""
            return f"Траекторий в области: {n} · пересчитано из st2{note}"
        png = folder / f"{choice.filename}.png"
        if n and png.is_file():
            try:
                picture = imread(png)
            except (OSError, ValueError):
                return f"Траекторий в области: {n} · сохранённый st4. Рисунок не читается."
            ax = self.area_figure.add_subplot()
            ax.imshow(picture)
            ax.set_axis_off()
        return f"Траекторий в области: {n} · сохранённый st4"
