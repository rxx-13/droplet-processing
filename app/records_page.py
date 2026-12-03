"""Вкладка «Записи»: список записей таблицы, кадры записи, поля таблицы, автозаполнение, сохранение.

Слева — все записи таблицы (CONDITIONS и RECORDS из settings здесь не действуют): готова ли запись
(диапазон кадров, rim, центр c_x/c_y) и есть ли результаты st1, st2, st4 в OUTPUT_DIR; несохранённые
правки — «*». Можно выделить несколько записей (Ctrl, Shift) — тогда правка поля применяется ко всем.

В середине — все кадры записи (не только диапазон) в одном из видов 1–5 (app/frame_view.py), шкала кадров
с подсветкой диапазона, кнопки «Начало = этот кадр», «Конец = этот кадр», «Центр затравки» (щелчок по
кадру -> c_x, c_y, px с 1) и «Размер бэга» (четыре щелчка: две точки по вертикали — высота, две по
горизонтали — длина; -> bag_hight, bag_length, мм, и bag_frame — номер кадра; недостающие колонки таблицы
добавляются). «Строка воды» — у значения SURFACE_ROW на вкладке «Настройки» кнопка «по кадру»: щелчок
по кадру задаёт SURFACE_ROW — в settings.py (если там число) или в колонку таблицы, имя которой записано
в SURFACE_ROW (только текущей записи; недостающая колонка добавляется). Номер кадра — номер файла записи,
как start_frame и fin_frame в таблице.
«Капли и PIV» (рядом с видами): «считать с текущими настройками» — кадры считаются заново (видно, что дадут
текущие rim и пороги); «взять из результатов st1» — виды 3–5 показывают сохранённое последним запуском st1
(SavedResults из lib/st1/preview.py, мгновенно; вид 2 считается всегда — его в результатах нет).

Если настройка задана именем колонки таблицы (`FPS = "fps"`, `SURFACE_ROW = "surface_row"`), а в строке
записи числа нет, запись всё равно открывается: исходный кадр показывается, причина пишется под кадром
(compute_error, `_speed_values`). Без `SURFACE_ROW` виды 2–5 не считаются, без `FPS` — только вид 5
(скорость), остальные виды работают.

Справа — две вкладки. «Таблица»: все колонки таблицы (набор — из заголовков, описание колонки — во
всплывающей подсказке). У пустого поля — кнопка-подсказка «← значение» предыдущей заполненной записи
(принять — нажать её или Enter в пустом поле); «Как у предыдущих» — заполнить пустые поля колонками,
одинаковыми во всех заполненных записях. rim — поле и ползунок: кадр сразу пересчитывается с новым rim
(виды 2–5). «Настройки»: значения settings.py и thresholds.py эксперимента (app/params_page.py) — правка
тоже сразу пересчитывает кадр. «Полная таблица…» (Ctrl+T) — отдельное окно со всей таблицей
(app/table_editor.py): правка любых ячеек, новые колонки, растягивание значений, отмена по шагам.

Правки хранятся в памяти (lib/common/table_edit.py) и пишутся в xlsx только по «Сохранить в таблицу»
(Ctrl+S): только изменённые ячейки; перед первой записью за сеанс — копия таблицы в
<OUTPUT_DIR>/table_backups. Ctrl+Z отменяет последнюю правку по шагам (Ctrl+Y — повторить): набор в поле,
движение ползунка rim, правка нескольких записей — каждый одним шагом; шаги таблицы и панели «Настройки»
идут в общем порядке (app/undo.py, UndoManager). После сохранения отменять нечего.

Связь с окном полной таблицы: щелчок в поле справа сообщает сигналом column_focused его колонку (окно
подсвечивает столбец); щелчок по ячейке в окне вызывает highlight_field — подсвечивает поле в сайдбаре
и прокручивает к нему. Правки в обоих местах — одни и те же: cells_changed (изменённые ячейки) и
table_reloaded (таблица перечитана или добавлена колонка).

Клавиши: ← → кадр (держать — быстро), Пробел — слайдшоу, Home End — первый / последний файл,
PgUp PgDn — запись, 1–5 — вид, M — капли MATLAB, B — удалённый бэг, Esc — отменить «центр затравки»,
«размер бэга» и «строку воды», Ctrl+T — полная таблица, Ctrl+Z / Ctrl+Y — отменить / повторить правку.
"""

import logging
import math
import time
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFormLayout, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QSlider,
                               QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QToolButton, QVBoxLayout,
                               QWidget)

from app.frame_view import PIV_VIEWS, FrameComputer, FrameScale, FrameView
from app.params_page import CHANGED_STYLE, INVALID_STYLE, ParamsPanel
from app.table_editor import TableEditor
from app.undo import UndoManager
from lib.common import files
from lib.common.records import COLUMN_NAMES, Record, _integer, project_path, record_setting
from lib.common.table_edit import EditableTable, TableSaveError, format_value, same_value
from lib.st1.preview import COMPUTED_VIEWS, VIEWS, FrameResult, SavedResults

log = logging.getLogger(__name__)

VIEW_KEYS = {"1": "frame", "2": "clean", "3": "droplets", "4": "piv", "5": "piv_matlab"}
BAG_COLUMNS = {"bag_height": "высота бэга, мм", "bag_length": "длина бэга, мм",
               "bag_frame": "номер кадра (файла), на котором измерен бэг"}  # описания добавляемых колонок
SURFACE_DESCRIPTION = "строка воды (с 1), начиная с которой вниз — вода"  # описание колонки SURFACE_ROW
BAG_STEPS = ("щёлкните низ или верх бэга",
             "щёлкните другой край бэга по высоте (точка встанет на ту же вертикаль)",
             "щёлкните край бэга по длине",
             "щёлкните другой край бэга по длине (точка встанет на ту же горизонталь)")
SAVED_VIEWS = {"droplets", "piv", "piv_matlab"}  # виды, которые можно взять из результатов st1
VIEW_BUTTONS = {"frame": "1 кадр", "clean": "2 без рима", "droplets": "3 капли", "piv": "4 PIV",
                "piv_matlab": "5 PIV как в MATLAB"}
POLL_MS = 100  # как часто забирать посчитанные в фоне кадры
SLIDESHOW_MS = 40  # шаг слайдшоу: до 25 кадров/с (если кадры готовы)
RIM_DELAY_MS = 200  # после правки rim или настроек кадр пересчитывается через эту паузу (пока двигают ползунок — ждёт)
HOLD_STEP_S = 0.15  # держат стрелку, а кадр ещё считается: следующий шаг не раньше чем через столько
LOOKAHEAD = 10  # сколько следующих кадров считать заранее (кроме всего диапазона записи)
BACKUP_FOLDER = "table_backups"  # копии таблицы перед сохранением — в этой папке внутри OUTPUT_DIR
RESULT_FILES = {"st1": ("st1_dir", "particles.mat"), "st2": ("st2_dir", "ptv_unfiltered.mat"),
                "st4": ("st4_dir", "_all_stat.dat")}
RIM_SLIDER_STEPS = 1000  # ползунок rim: логарифмическая шкала от 10 до 100 000 px²
HIGHLIGHT_STYLE = "QLineEdit { background: #e4efff; }"  # поле, чей столбец выбран в полной таблице
HELP = ("← →  кадр (держать — быстро)    Пробел  слайдшоу    Home End  первый / последний файл    "
        "PgUp PgDn  запись    1–5  вид    M  капли MATLAB    B  удалённый бэг    "
        "колесо мыши — увеличение, перетаскивание — сдвиг")


def rim_to_slider(rim: float) -> int:
    """rim, px² -> положение ползунка (логарифмическая шкала от 10 до 100 000)."""
    return round(RIM_SLIDER_STEPS * (math.log10(min(max(rim, 10.0), 1e5)) - 1) / 4)


def slider_to_rim(position: int) -> int:
    """Положение ползунка -> rim, px², округлённый до двух значащих цифр."""
    return int(float(f"{10 ** (1 + 4 * position / RIM_SLIDER_STEPS):.2g}"))


class Field(QWidget):
    """Поле одной колонки таблицы: строка ввода и кнопка-подсказка «← значение» (принять одним нажатием).
    header — заголовок колонки; description — её описание из 2-й строки таблицы. focused — нажали в поле
    (для подсветки его столбца в окне полной таблицы)."""

    focused = Signal(str)  # заголовок колонки

    def __init__(self, header: str, description: str) -> None:
        super().__init__()
        self.header, self.description = header, description or header
        self.highlighted = False  # подсвечено: выбран его столбец в полной таблице
        self._changed, self._error = False, ""
        self.edit = QLineEdit()
        self.edit.setToolTip(self.description)
        self.edit.installEventFilter(self)
        self.hint = QToolButton()
        self.hint.setVisible(False)
        self.hint.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.hint)

    def eventFilter(self, obj: Any, event: Any) -> bool:
        """Нажали в поле (фокус на строке ввода) — сообщить его колонку."""
        if obj is self.edit and event.type() == QEvent.Type.FocusIn:
            self.focused.emit(self.header)
        return super().eventFilter(obj, event)

    def show_value(self, text: str | None, placeholder: str, changed: bool, hint: str | None, hint_tip: str) -> None:
        """Показать значение (None — не трогать набираемый текст), отметку правки и подсказку."""
        if text is not None and self.edit.text() != text:
            self.edit.setText(text)
        self.edit.setPlaceholderText(placeholder)
        self.mark(changed)
        self.hint.setVisible(hint is not None)
        if hint is not None:
            self.hint.setText("← " + (hint if len(hint) <= 18 else hint[:17] + "…"))
            self.hint.setToolTip(hint_tip)

    def set_highlight(self, on: bool) -> None:
        """Подсветить поле (выбран его столбец в полной таблице); отметки правки и ошибки важнее."""
        self.highlighted = on
        self.mark(self._changed, self._error)

    def mark(self, changed: bool, error: str = "") -> None:
        """Подсветка поля: жёлтым — несохранённая правка, красным — ошибка ввода (текст — в подсказке),
        голубым — выбран его столбец в полной таблице."""
        self._changed, self._error = changed, error
        style = (INVALID_STYLE if error else CHANGED_STYLE if changed
                 else HIGHLIGHT_STYLE if self.highlighted else "")
        self.edit.setStyleSheet(style)
        self.edit.setToolTip(f"{error}\n\n{self.description}" if error else self.description)


class RecordsPage(QWidget):
    """Вкладка «Записи». settings, thresholds — модули эксперимента (или объекты с теми же именами);
    workers — число фоновых процессов расчёта кадров (по умолчанию все ядра, кроме одного; 0 — без них)."""

    changed = Signal()  # изменились несохранённые правки (окно обновит заголовок)
    message = Signal(str)  # сообщение для строки состояния
    cells_changed = Signal(object)  # [(строка, колонка)] — изменённые ячейки (окно полной таблицы)
    table_reloaded = Signal()  # таблица перечитана или в ней появилась/исчезла колонка
    column_focused = Signal(str)  # нажали в поле колонки (окно полной таблицы подсветит её столбец)

    def __init__(self, settings: ModuleType, thresholds: ModuleType, workers: int | None = None) -> None:
        super().__init__()
        self.settings, self.thresholds = settings, thresholds
        self.table: EditableTable | None = None
        self.table_editor: TableEditor | None = None  # окно полной таблицы (открывается по Ctrl+T)
        self.undo_manager = UndoManager()  # общая отмена: правки таблицы и настроек в одном порядке
        self.highlighted_field: str | None = None  # поле, подсвеченное щелчком по ячейке полной таблицы
        self.i = -1  # текущая запись (строка таблицы, с 0); её кадры показываются
        self.selected: list[int] = []  # выделенные записи: правка поля — для всех них
        self.frames: files.Frames | None = None
        self.frames_error = ""
        self.number = 1  # текущий кадр — номер файла записи, с 1
        self.view_name = "frame"
        self.show_matlab = True
        self.show_bag = False  # полупрозрачная подсветка удалённого бэга на виде «капли»
        self.pick_mode = False  # ждём щелчок по кадру: строка станет SURFACE_ROW
        self.matlab: tuple[list[np.ndarray], list[np.ndarray]] | None = None  # капли MATLAB по кадрам диапазона
        self.can_compute = False  # заданы кадры и rim (без них виды 2–5 не считаются)
        self.compute_error = ""  # почему расчёт невозможен (нет числа в колонке таблицы, например surface_row)
        self.bag_points: list[tuple[float, float]] = []  # точки разметки бэга (до четырёх), px с 1
        self.source = "compute"  # капли и PIV: "compute" — считать, "file" — из результатов st1
        self.saved: SavedResults | None = None  # результаты st1 текущей записи (читаются при первом показе)
        self.saved_key: tuple | None = None  # (файл, время записи) прочитанных результатов
        self.saved_error = ""
        self.legacy_ranges: dict[tuple[Path, int], tuple[int | None, int | None]] = {}
        self.matlab_file: tuple[Path, int] | None = None
        self.waiting = False  # показан исходный кадр, потому что нужный вид ещё считается
        self.wanted: list[int] = []  # кадры, поставленные в фоновый расчёт
        self.rest_pending = False  # кадры впрок поставить в расчёт, когда посчитается текущий
        self.info_text, self.info_error = "", False
        self.last_step = 0.0
        self.backed_up: set[Path] = set()  # таблицы, копия которых в этом сеансе уже сделана
        self.results_present: dict[int, dict[str, bool]] = {}
        self.frame_cache: dict[int, np.ndarray] = {}
        self.fields: dict[str, Field] = {}
        self.field_labels: dict[str, QLabel] = {}  # подписи полей (подсвечиваются жирным вместе с полем)
        self.form_scroll: QScrollArea | None = None
        self.rim_slider: QSlider | None = None
        self.computer = FrameComputer(workers)
        self._build()
        self._make_shortcuts()
        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(POLL_MS)
        self.poll_timer.timeout.connect(self._poll)
        self.poll_timer.start()
        self.slideshow_timer = QTimer(self)
        self.slideshow_timer.setInterval(SLIDESHOW_MS)
        self.slideshow_timer.timeout.connect(self._slideshow_step)
        self.rim_timer = QTimer(self)
        self.rim_timer.setSingleShot(True)
        self.rim_timer.setInterval(RIM_DELAY_MS)
        self.rim_timer.timeout.connect(self.recompute)
        self.params_timer = QTimer(self)
        self.params_timer.setSingleShot(True)
        self.params_timer.setInterval(RIM_DELAY_MS)
        self.params_timer.timeout.connect(self.apply_parameters)
        self.load(settings, thresholds)

    # ------------------------------------------------------------------ разметка

    def _build(self) -> None:
        """Разметка вкладки: список записей | кадр | поля таблицы."""
        self.list = QTableWidget(0, 5)
        self.list.setHorizontalHeaderLabels(["Запись", "Готова", "st1", "st2", "st4"])
        self.list.verticalHeader().setVisible(False)
        self.list.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.list.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, 5):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.list.currentCellChanged.connect(lambda row, *_: self._current_changed(row))
        self.list.itemSelectionChanged.connect(self._selection_changed)

        def button(text: str, slot: Any = None, tip: str = "", checkable: bool = False) -> QPushButton:
            b = QPushButton(text)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # чтобы Пробел и стрелки не нажимали кнопки
            b.setToolTip(tip)
            b.setCheckable(checkable)
            if slot is not None:
                b.clicked.connect(lambda checked=False: slot())
            return b

        self.title = QLabel()
        bold = QFont()
        bold.setBold(True)
        self.title.setFont(bold)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.view = FrameView()
        self.view.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.view.clicked.connect(self._frame_clicked)
        self.scale = FrameScale()
        self.scale.chosen.connect(self.go)

        self.play_button = button("▶ Слайдшоу", self.toggle_slideshow, "Пробел")
        self.frame_label = QLabel()
        self.start_button = button("Начало = этот кадр", lambda: self._set_frame_column("start_frame"),
                                   "start_frame = номер текущего файла")
        self.fin_button = button("Конец = этот кадр", lambda: self._set_frame_column("fin_frame"),
                                 "fin_frame = номер текущего файла")
        self.center_button = button("Центр затравки", None, "Нажать, затем щёлкнуть по кадру — c_x, c_y "
                                    "выделенных записей (Esc — отмена)", checkable=True)
        self.center_button.toggled.connect(self._center_mode)
        self.bag_button = button("Размер бэга", None, "Нажать и щёлкнуть по кадру четыре точки: две по вертикали — "
                                 "высота бэга,\nдве по горизонтали — длина (Esc — отмена). Сохраняется в bag_hight, "
                                 "bag_length (мм) и bag_frame (кадр)", checkable=True)
        self.bag_button.toggled.connect(self._bag_mode)
        navigation = QHBoxLayout()
        for text, slot, tip in (("⏮", lambda: self.go(1), "первый файл (Home)"),
                                ("◀", lambda: self.step(-1), "предыдущий кадр (←)")):
            navigation.addWidget(button(text, slot, tip))
        navigation.addWidget(self.play_button)
        for text, slot, tip in (("▶", lambda: self.step(1), "следующий кадр (→)"),
                                ("⏭", lambda: self.go(self.count), "последний файл (End)")):
            navigation.addWidget(button(text, slot, tip))
        navigation.addWidget(self.frame_label)
        navigation.addStretch(1)
        for b in (self.start_button, self.fin_button, self.center_button, self.bag_button):
            navigation.addWidget(b)

        views = QHBoxLayout()
        self.view_buttons: dict[str, QPushButton] = {}
        group = QButtonGroup(self)
        for key, name in VIEW_KEYS.items():
            b = button(VIEW_BUTTONS[name], lambda v=name: self.set_view(v), f"{VIEWS[name]} (клавиша {key})",
                       checkable=True)
            group.addButton(b)
            views.addWidget(b)
            self.view_buttons[name] = b
        self.matlab_box = QCheckBox("капли MATLAB (M)")
        self.matlab_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.matlab_box.setChecked(True)
        self.matlab_box.toggled.connect(self._matlab_toggled)
        views.addWidget(self.matlab_box)
        self.bag_box = QCheckBox("удалённый бэг (B)")
        self.bag_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.bag_box.setToolTip("Полупрозрачная подсветка того, что удалено как рим, крупные брызги и вода\n"
                                "(вид «3 капли»). В результатах st1 маски удалённого нет — она есть только "
                                "при расчёте кадра.")
        self.bag_box.toggled.connect(self._bag_toggled)
        views.addWidget(self.bag_box)
        views.addSpacing(16)
        views.addWidget(QLabel("Капли и PIV:"))
        self.source_box = QComboBox()
        self.source_box.addItem("считать с текущими настройками", "compute")
        self.source_box.addItem("взять из результатов st1", "file")
        self.source_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.source_box.setToolTip(
            "Откуда виды 3–5 берут капли и PIV.\n"
            "Считать — заново, с текущими rim и порогами (для подбора; 1–2 с на кадр).\n"
            "Из результатов st1 — то, что сохранил последний запуск st1 (сразу; если пороги с тех пор\n"
            "меняли, это старые капли). Вид 2 считается всегда — его в результатах нет.")
        self.source_box.currentIndexChanged.connect(lambda _: self._source_changed())
        views.addWidget(self.source_box)
        views.addStretch(1)
        views.addWidget(button("Весь кадр", self.view.fit, "показать кадр целиком"))
        hint = QLabel(HELP)
        hint.setStyleSheet("color: #707070;")
        hint.setWordWrap(True)

        center = QWidget()
        column = QVBoxLayout(center)
        column.setContentsMargins(4, 0, 4, 0)
        column.addWidget(self.title)
        column.addWidget(self.info)
        column.addWidget(self.view, 1)
        column.addWidget(self.scale)
        column.addLayout(navigation)
        column.addLayout(views)
        column.addWidget(hint)

        self.form_title = QLabel()
        self.form_title.setFont(bold)
        self.form_title.setWordWrap(True)
        self.form_note = QLabel()
        self.form_note.setWordWrap(True)
        self.form = QFormLayout()
        self.full_table_button = button("Полная таблица…", self.open_table_editor,
                                        "Окно всей таблицы: правка ячеек, новые колонки, растягивание значений, "
                                        "отмена по шагам (Ctrl+T)")
        self.like_button = button("Как у предыдущих", self.fill_like_previous)
        self.save_button = button("Сохранить в таблицу (Ctrl+S)", self.save,
                                  "Записать в xlsx изменённые ячейки и новые колонки")
        self.changes_label = QLabel()
        panel = QWidget()
        side = QVBoxLayout(panel)
        side.addWidget(self.full_table_button)
        side.addSpacing(6)
        side.addWidget(self.form_title)
        side.addWidget(self.form_note)
        side.addLayout(self.form)
        side.addWidget(self.like_button)
        side.addSpacing(12)
        side.addWidget(self.save_button)
        side.addWidget(self.changes_label)
        side.addStretch(1)
        scroll = QScrollArea()
        self.form_scroll = scroll
        scroll.setWidgetResizable(True)
        scroll.setWidget(panel)
        self.params = ParamsPanel()
        self.params.pick_requested.connect(self._pick_setting)
        self.params.edited.connect(lambda: self.params_timer.start())
        self.params.changed.connect(self.changed.emit)
        self.params.message.connect(self.message.emit)
        self.params.step_made.connect(self._params_step)
        self.params.history_reset.connect(lambda: self.undo_manager.forget(self.params))
        self.side = QTabWidget()
        self.side.addTab(scroll, "Таблица")
        self.side.addTab(self.params, "Настройки")
        self.side.setTabToolTip(0, "поля таблицы записей выделенных записей")
        self.side.setTabToolTip(1, "settings.py и thresholds.py эксперимента: правка сразу пересчитывает кадр")

        self.list.setMinimumWidth(330)
        self.side.setMinimumWidth(360)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self.list)
        splitter.addWidget(center)
        splitter.addWidget(self.side)
        splitter.setStretchFactor(1, 1)
        splitter.setChildrenCollapsible(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)
        self.view_buttons[self.view_name].setChecked(True)

    def _make_shortcuts(self) -> None:
        """Клавиши вкладки. В поле ввода цифры, стрелки, Home, End и Пробел работают как обычно."""
        keys = {"Right": lambda: self.step(1), "Left": lambda: self.step(-1), "Space": self.toggle_slideshow,
                "Home": lambda: self.go(1), "End": lambda: self.go(self.count),
                "PgDown": lambda: self.switch_record(1), "PgUp": lambda: self.switch_record(-1),
                "M": lambda: self.matlab_box.toggle(), "B": lambda: self.bag_box.toggle(),
                "Esc": self._cancel_marking}
        keys.update({key: (lambda v=view: self.set_view(v)) for key, view in VIEW_KEYS.items()})
        for key, slot in keys.items():
            QShortcut(QKeySequence(key), self).activated.connect(slot)
        shortcut = QShortcut(QKeySequence("Ctrl+T"), self)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)  # не в других вкладках окна
        shortcut.activated.connect(self.open_table_editor)

    def _build_form(self) -> None:
        """Поля всех колонок таблицы (после смены таблицы); под rim — ползунок."""
        while self.form.rowCount():
            self.form.removeRow(0)
        self.fields, self.field_labels, self.rim_slider = {}, {}, None
        if self.table is None:
            self.highlighted_field = None
            return
        rim_header = self.table.column("rim")
        for header in self.table.headers:
            field = Field(header, self.table.descriptions.get(header, ""))
            field.edit.textEdited.connect(lambda text, h=header: self._field_edited(h, text))
            field.edit.returnPressed.connect(lambda h=header: self._accept_suggestion(h))
            field.hint.clicked.connect(lambda checked=False, h=header: self._accept_suggestion(h))
            field.focused.connect(self._field_focused)
            label = QLabel(header)
            label.setToolTip(field.description)
            label.setBuddy(field.edit)  # щелчок по подписи — ввод в поле (и подсветка столбца)
            self.form.addRow(label, field)
            self.fields[header] = field
            self.field_labels[header] = label
            if header == rim_header:
                self.rim_slider = QSlider(Qt.Orientation.Horizontal)
                self.rim_slider.setRange(0, RIM_SLIDER_STEPS)
                self.rim_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                self.rim_slider.setToolTip("rim — порог площади, px²: объекты крупнее закрашиваются как рим.\n"
                                           "Вправо — порог больше, закрашивается меньше. Шкала 10…100 000.")
                self.rim_slider.valueChanged.connect(self._rim_slider_moved)
                self.rim_slider.sliderReleased.connect(self._break_merge)
                self.form.addRow("", self.rim_slider)
        if self.highlighted_field not in self.fields:
            self.highlighted_field = None
        if self.highlighted_field is not None:
            self.highlight_field(self.highlighted_field)

    # ------------------------------------------------------------------ эксперимент и таблица

    def load(self, settings: ModuleType, thresholds: ModuleType) -> None:
        """Открыть эксперимент или перечитать его настройки и таблицу (модули settings и thresholds).
        Несохранённые правки таблицы и настроек тех же файлов остаются (таблица тогда не перечитывается)."""
        self.params.load(settings, thresholds)
        self._open_experiment(*self.params.working())

    def apply_parameters(self) -> None:
        """Применить правки панели «Настройки» (после короткой паузы): пересчитать кадр; если поменялись пути —
        перечитать таблицу, кадры записи, отметки результатов."""
        settings, thresholds = self.params.working()
        old = self.settings
        loaded_path = self.table.path if self.table is not None else project_path(old.TABLE_FILE)
        if project_path(settings.TABLE_FILE) != loaded_path:
            if self.has_changes:
                self.message.emit("Таблица не сменена: в ней несохранённые правки — сначала сохраните их")
            else:
                self._open_experiment(settings, thresholds)
            return
        self.settings, self.thresholds = settings, thresholds
        paths = ("IMAGES_DIR", "OUTPUT_DIR", "MATLAB_RESULTS_DIR")
        if any(getattr(settings, name, None) != getattr(old, name, None) for name in paths) and self.i >= 0:
            self._fill_list()
            self.open_record(self.i, self.number)
            return
        self.recompute()

    def _open_experiment(self, settings: Any, thresholds: Any) -> None:
        """Таблица, список, поля и текущая запись для настроек settings и порогов thresholds. Если в той же
        таблице есть несохранённые правки, она не перечитывается."""
        path = project_path(settings.TABLE_FILE)
        same_table = self.table is not None and self.table.path == path
        if not same_table and self.has_changes:
            self.message.emit("Таблица не сменена: в ней несохранённые правки — сначала сохраните их")
            return
        self.settings, self.thresholds = settings, thresholds
        old_i, old_number = self.i, self.number
        old_table = self.table
        key = old_table.row_key(old_i) if same_table and 0 <= old_i < len(old_table) else None
        if not (same_table and self.table.dirty):
            try:
                self.table = EditableTable(path)
            except Exception as error:
                log.exception("Не удалось прочитать таблицу")
                self.table = None
                self.message.emit(f"Не удалось прочитать таблицу {path}: {error}")
        if self.table is not old_table:  # таблица перечитана — её прежние шаги отмены устарели
            if old_table is not None:
                old_table.on_step = None
            self.undo_manager.forget(old_table)
        if self.table is not None:
            self.table.on_step = self._table_step
        self._build_form()
        self._fill_list()
        if self.table is None or not len(self.table):
            self.i, self.selected, self.frames = -1, [], None
            self.frames_error = "в таблице нет записей" if self.table is not None else "таблица не прочитана"
            self.draw()
            self._fill_form()
            self.table_reloaded.emit()
            return
        i = self.table.row_for(key)
        self._select(i if i is not None else 0, old_number if i is not None else None)
        self.table_reloaded.emit()

    def _select(self, i: int, number: int | None = None) -> None:
        """Выделить одну запись i и открыть её (на кадре number, по умолчанию — начало диапазона)."""
        self.list.blockSignals(True)
        self.list.clearSelection()
        self.list.setCurrentCell(i, 0)
        self.list.selectRow(i)
        self.list.blockSignals(False)
        self.open_record(i, number)
        self._selection_changed()

    def _fill_list(self) -> None:
        """Список записей: отметки «готова», результаты st1, st2, st4."""
        self.list.blockSignals(True)
        n = len(self.table) if self.table is not None else 0
        self.list.setRowCount(n)
        self.results_present = {}
        for i in range(n):
            record = self.table.record(i)
            output = Path(self.settings.OUTPUT_DIR)
            self.results_present[i] = {
                stage: record is not None and (getattr(record, folder)(output) / name).exists()
                for stage, (folder, name) in RESULT_FILES.items()}
            self._update_row(i)
        self.list.blockSignals(False)

    @staticmethod
    def readiness(record: Record | None) -> str:
        """Готова ли запись к обработке: «✓» или чего не хватает."""
        if record is None:
            return "нет пути"
        missing = [what for what, ok in (("кадры", record.has_frames), ("rim", record.rim is not None),
                                         ("центр", record.cx is not None and record.cy is not None)) if not ok]
        return "нет: " + ", ".join(missing) if missing else "✓"

    def _update_row(self, i: int) -> None:
        """Строка списка записей i (после правки)."""
        record = self.table.record(i)
        changed = self.table.changed(i)
        ready = self.readiness(record)
        texts = [self.table.name(i) + (" *" if changed else ""), ready,
                 *("✓" if self.results_present.get(i, {}).get(stage) else "" for stage in RESULT_FILES)]
        for column, text in enumerate(texts):
            item = self.list.item(i, column)
            if item is None:
                item = QTableWidgetItem()
                self.list.setItem(i, column, item)
            item.setText(text)
            if column > 0:
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        name = self.list.item(i, 0)
        font = name.font()
        font.setBold(changed)
        name.setFont(font)
        name.setToolTip(f"{self.table.name(i)}\nпапка кадров: {record.path if record else '—'}")
        self.list.item(i, 1).setForeground(QBrush(QColor("#1a8f1a" if ready == "✓" else "#808080")))

    def refresh_results(self) -> None:
        """Заново проверить, есть ли у записей результаты st1, st2, st4 (после обработки)."""
        self._fill_list()

    @property
    def has_changes(self) -> bool:
        """Есть ли несохранённые правки таблицы (ячейки или добавленные колонки)."""
        return self.table is not None and self.table.dirty

    def discard(self) -> None:
        """Забыть все несохранённые правки: перечитать таблицу из файла (история отмены очищается)."""
        if self.table is None:
            return
        key = self.table.row_key(self.i) if 0 <= self.i < len(self.table) else None
        try:
            self.table.discard()
        except Exception:  # файл тем временем пропал или испорчен — правки всё равно забыть
            log.exception("Не удалось перечитать таблицу")
            self.table.changes.clear()
            self.table.new_columns.clear()
            self.table.clear_history()
        self.undo_manager.forget(self.table)
        self._build_form()
        self._fill_list()
        if len(self.table):
            i = self.table.row_for(key)
            self._select(i if i is not None else 0, self.number if i is not None else None)
        else:
            self.i, self.selected, self.frames = -1, [], None
            self.draw()
            self._fill_form()
        self._update_counts()
        self.changed.emit()
        self.table_reloaded.emit()
        self._apply_pending_table()

    def save(self) -> bool:
        """Записать правки в таблицу (только изменённые ячейки и добавленные колонки); перед первой записью
        за сеанс — копия таблицы в <OUTPUT_DIR>/table_backups. True — записано или нечего записывать."""
        if not self.has_changes:
            self.message.emit("Нет несохранённых правок")
            return True
        path = self.table.path
        key = self.table.row_key(self.i) if 0 <= self.i < len(self.table) else None
        backup_dir = None if path in self.backed_up else project_path(self.settings.OUTPUT_DIR) / BACKUP_FOLDER
        try:
            self._remember_legacy_ranges()
            backup = self.table.save(backup_dir)
        except TableSaveError as error:
            QMessageBox.warning(self, "Таблица не сохранена", str(error))
            return False
        except Exception as error:
            log.exception("Не удалось сохранить таблицу")
            QMessageBox.critical(self, "Таблица не сохранена", f"{type(error).__name__}: {error}")
            return False
        if backup is not None:
            self.backed_up.add(path)
        self.undo_manager.forget(self.table)  # сохранено — отменять прежние шаги нельзя
        self._build_form()  # в таблице могли появиться новые колонки
        self._fill_list()
        if len(self.table):
            i = self.table.row_for(key)
            self._select(i if i is not None else 0, self.number if i is not None else None)
        else:
            self.i, self.selected, self.frames = -1, [], None
            self.frames_error = "в таблице нет записей"
            self.draw()
            self._fill_form()
        self._update_counts()
        self.changed.emit()
        self.table_reloaded.emit()
        self.message.emit(f"Сохранено в {path.name}" + (f"; копия прежней таблицы — {backup}" if backup else ""))
        self._apply_pending_table()
        return True

    def _original_range(self, row: int) -> tuple[int | None, int | None]:
        """Диапазон записи до несохранённых правок таблицы."""
        return tuple(_integer(self.table.original(row, header)) if (header := self.table.column(key)) else None
                     for key in ("start_frame", "fin_frame"))

    def _remember_legacy_ranges(self) -> None:
        """До сохранения правки диапазона запомнить старую привязку файлов без метаданных."""
        columns = {self.table.column(key) for key in ("start_frame", "fin_frame")}
        rows = {row for row, column in self.table.changes if column in columns}
        roots = (self.settings.OUTPUT_DIR, getattr(self.settings, "MATLAB_RESULTS_DIR", None))
        for row in rows:
            record = self.table.record(row)
            if record is None:
                continue
            for root in filter(None, roots):
                path = record.st1_dir(Path(root)) / "particles.mat"
                if path.is_file():
                    self.legacy_ranges.setdefault((path, path.stat().st_mtime_ns), self._original_range(row))

    def _apply_pending_table(self) -> None:
        """Перейти на отложенный TABLE_FILE после сохранения или отмены правок старой таблицы."""
        (settings, _) = self.params.working()
        if self.table is not None and project_path(settings.TABLE_FILE) != self.table.path:
            self.apply_parameters()

    # ------------------------------------------------------------------ записи и поля

    def _current_changed(self, row: int) -> None:
        """Щелчок или стрелки в списке: открыть запись row."""
        if row >= 0 and row != self.i:
            self.open_record(row)

    def _selection_changed(self) -> None:
        """Изменилось выделение в списке: поля показывают выделенные записи."""
        rows = sorted({index.row() for index in self.list.selectionModel().selectedRows()})
        self.selected = rows or ([self.i] if self.i >= 0 else [])
        self._fill_form()

    def switch_record(self, step: int) -> None:
        """Предыдущая (step = −1) или следующая (+1) запись списка."""
        if self.table is not None and 0 <= self.i + step < len(self.table):
            self._select(self.i + step)

    def _fill_form(self) -> None:
        """Поля: значения выделенных записей (у разных значений — пустое поле «разные»), кнопки."""
        rows = self.selected
        single = len(rows) == 1
        if self.table is None or not rows:
            self.form_title.setText("")
            self.form_note.setText("")
        else:
            self.form_title.setText(self.table.name(rows[0]) if single else f"Выделено записей: {len(rows)}")
            self.form_note.setText("" if single else "Правка поля применяется ко всем выделенным записям.")
            for header in self.fields:
                self._show_field(header)
            self._sync_rim_slider()
            common = self.table.common_values(exclude=rows[0] if single else None)
            self.like_button.setToolTip(
                "Заполнить пустые поля значениями, одинаковыми во всех заполненных записях:\n"
                + (", ".join(f"{h} = {format_value(v)}" for h, v in common.items()) if common
                   else "таких нет (нужны хотя бы две заполненные записи)"))
        frames_ok = self.table is not None and self.count > 0 and self.i in rows
        for key, b in (("start_frame", self.start_button), ("fin_frame", self.fin_button)):
            b.setEnabled(frames_ok and single and self.table.column(key) is not None)
        self.center_button.setEnabled(frames_ok and self.table.column("cx") is not None
                                      and self.table.column("cy") is not None)
        self.bag_button.setEnabled(frames_ok and single)
        self.like_button.setEnabled(bool(rows))
        self._update_counts()

    def _show_field(self, header: str, keep_text: bool = False) -> None:
        """Поле колонки header: значение выделенных записей, отметка правки, подсказка.
        keep_text — не трогать текст (его сейчас набирают)."""
        rows = self.selected
        values = [self.table.value(i, header) for i in rows]
        same = all(same_value(v, values[0]) for v in values)
        changed = any(self.table.changed(i, header) for i in rows)
        hint, tip = None, ""
        suggestion = self.table.suggestion(rows[0], header) if len(rows) == 1 else None
        if suggestion is not None:
            j, value = suggestion
            hint = format_value(value)
            tip = f"Как у записи {self.table.name(j)}: {hint}.\nНажмите (или Enter в пустом поле), чтобы принять."
        text = None if keep_text else (format_value(values[0]) if same else "")
        self.fields[header].show_value(text, "" if same else "разные", changed, hint, tip)

    def _update_counts(self) -> None:
        """Подпись «несохранённых правок» и доступность кнопки «Сохранить»."""
        n = len(self.table.changes) + len(self.table.new_columns) if self.table is not None else 0
        self.changes_label.setText(f"Несохранённых правок: {n}" if n else "Все правки сохранены")
        self.save_button.setEnabled(n > 0)

    def _field_edited(self, header: str, text: str) -> None:
        """Пользователь набрал текст в поле: правка для всех выделенных записей (ошибка — красным).
        Весь набор в поле — один шаг отмены (merge)."""
        try:
            value = self.table.parse(header, text)
        except ValueError as error:
            self.fields[header].mark(False, str(error))
            return
        self.set_value(header, value, keep_text=True, merge=f"поле:{header}")

    def _accept_suggestion(self, header: str) -> None:
        """Принять подсказку «← значение» для пустого поля (одна выделенная запись)."""
        if len(self.selected) == 1:
            suggestion = self.table.suggestion(self.selected[0], header)
            if suggestion is not None:
                self.set_value(header, suggestion[1])

    def set_value(self, header: str, value: Any, rows: list[int] | None = None, keep_text: bool = False,
                  merge: str | None = None) -> None:
        """Правка колонки header у записей rows (по умолчанию — у выделенных); кадр и список обновляются.

        Несколько записей сразу — один шаг отмены; merge — серия правок одного поля подряд (набор текста,
        ползунок), она тоже становится одним шагом.
        """
        if self.table is None or header is None:
            return
        rows = self.selected if rows is None else rows
        if not rows:
            return
        if merge is None and len(rows) > 1:
            with self.table.batch():
                for i in rows:
                    self.table.set(i, header, value)
        else:
            for i in rows:
                self.table.set(i, header, value, merge=merge)
        self._cells_done([(i, header, value) for i in rows], keep_text)

    def apply_cells(self, cells: list[tuple[int, str, Any]]) -> int:
        """Записать несколько ячеек [(строка, колонка, значение)] одной правкой (один шаг Ctrl+Z);
        возвращает число действительно изменённых ячеек."""
        if self.table is None:
            return 0
        changes = [(i, header, value) for i, header, value in cells
                   if not same_value(value, self.table.value(i, header))]
        if not changes:
            self.message.emit("Значения уже такие — менять нечего")
            return 0
        with self.table.batch():
            for i, header, value in changes:
                self.table.set(i, header, value)
        self._cells_done(changes)
        return len(changes)

    def fill_down(self, source: int, rows: list[int], headers: list[str]) -> int:
        """Растянуть значения строки source по колонкам headers на строки rows (один шаг отмены);
        возвращает число изменённых ячеек."""
        if self.table is None:
            return 0
        cells = self.table.fill_down(source, rows, headers)
        if not cells:
            self.message.emit("Растягивать нечего: значения уже такие")
            return 0
        self._cells_done(cells)
        self.message.emit(f"Растянуто: {len(cells)} ячеек")
        return len(cells)

    def fill_right(self, source: str, headers: list[str], rows: list[int]) -> int:
        """Растянуть значения колонки source по колонкам headers на строки rows (один шаг отмены);
        возвращает число изменённых ячеек."""
        if self.table is None:
            return 0
        cells = self.table.fill_right(source, headers, rows)
        if not cells:
            self.message.emit("Растягивать нечего: значения уже такие")
            return 0
        self._cells_done(cells)
        self.message.emit(f"Растянуто: {len(cells)} ячеек")
        return len(cells)

    def _cells_done(self, cells: list[tuple[int, str, Any]], keep_text: bool = False) -> None:
        """После правок ячеек: список записей, поля, подписи, сигналы и пересчёт кадра текущей записи."""
        rows = sorted({i for i, _, _ in cells})
        for i in rows:
            self._update_row(i)
        for header in {header for _, header, _ in cells}:
            if header in self.fields and any(i in self.selected for i in rows):
                self._show_field(header, keep_text)
        self._update_counts()
        self.changed.emit()
        self.cells_changed.emit([(i, header) for i, header, _ in cells])
        if self.i in rows:
            for header in {header for i, header, _ in cells if i == self.i}:
                self._current_values_changed(header)

    def fill_like_previous(self) -> None:
        """«Как у предыдущих»: пустые поля выделенных записей — значениями, одинаковыми во всех заполненных
        (все заполнения — один шаг отмены)."""
        if self.table is None:
            return
        filled: set[str] = set()
        with self.table.batch():
            for i in self.selected:
                filled.update(self.table.fill_like_previous(i))
                self._update_row(i)
        self._fill_form()
        self._update_counts()
        self.changed.emit()
        self.cells_changed.emit([(i, header) for i in self.selected for header in filled])
        if self.i in self.selected:
            for header in filled:
                self._current_values_changed(header)
        self.message.emit(f"Заполнено: {', '.join(sorted(filled))}" if filled else "Заполнять нечего")

    # ------------------------------------------------------------------ отмена правок

    def undo(self) -> bool:
        """Отменить последнюю правку — таблицы или настроек, где бы ни был курсор (Ctrl+Z)."""
        text = self.undo_manager.undo()
        if text is not None:
            self.message.emit(f"Отменено: {text}")
        return text is not None

    def redo(self) -> bool:
        """Повторить последнюю отменённую правку (Ctrl+Y)."""
        text = self.undo_manager.redo()
        if text is not None:
            self.message.emit(f"Повторено: {text}")
        return text is not None

    def _table_step(self, text: str) -> None:
        """Новая правка таблицы — в общую историю отмены приложения."""
        self.params._break_merge()
        self.undo_manager.record(self.table, text, self._undo_table, self._redo_table)

    def _params_step(self, name: str) -> None:
        """Новая правка настроек — в общую историю отмены приложения."""
        if self.table is not None:
            self.table.break_merge()
        self.undo_manager.record(self.params, name, self.params.undo, self.params.redo)

    def _undo_table(self) -> bool:
        """Отменить шаг таблицы (вызывает общая отмена приложения)."""
        step = self.table.undo() if self.table is not None else None
        return self._history_done(step)

    def _redo_table(self) -> bool:
        """Повторить шаг таблицы (вызывает общая отмена приложения)."""
        step = self.table.redo() if self.table is not None else None
        return self._history_done(step)

    def _history_done(self, step: Any) -> bool:
        """После отмены или повтора шага таблицы: список, поля, полная таблица и кадр текущей записи."""
        if self.table is None or step is None:
            return False
        columns = [header for header, _ in step.columns]
        rows = sorted({edit.i for edit in step.edits})
        if columns:
            self._build_form()
        for i in rows:
            if i < len(self.table):
                self._update_row(i)
        if columns:
            self._fill_form()
        else:
            for header in {edit.header for edit in step.edits}:
                if header in self.fields and any(edit.i in self.selected for edit in step.edits):
                    self._show_field(header)
        self._update_counts()
        self.changed.emit()
        self.cells_changed.emit([(edit.i, edit.header) for edit in step.edits])
        if columns:
            self.table_reloaded.emit()
        if self.i >= 0:
            for header in {edit.header for edit in step.edits if edit.i == self.i}:
                self._current_values_changed(header)
        return True

    def add_column(self, header: str, description: str = "") -> bool:
        """Добавить колонку в таблицу (в файл — по Ctrl+S); False — такая уже есть."""
        header = header.strip()
        if self.table is None or not header or header in self.table.headers:
            return False
        self.table.add_column(header, description)
        self._build_form()
        self._fill_form()
        self._update_counts()
        self.changed.emit()
        self.table_reloaded.emit()
        return True

    # ------------------------------------------------------------------ связь с полной таблицей

    def open_table_editor(self) -> None:
        """Открыть (или поднять) окно полной таблицы — все записи и колонки (Ctrl+T)."""
        if self.table is None:
            self.message.emit("Таблица не прочитана — окно не открыть")
            return
        if self.table_editor is None:
            self.table_editor = TableEditor(self)
        self.table_editor.refresh()  # скрытое окно запомнит, что надо перестроить
        self.table_editor.show()
        self.table_editor.raise_()
        self.table_editor.activateWindow()

    def highlight_field(self, header: str | None) -> None:
        """Подсветить поле колонки header в сайдбаре и прокрутить к нему (щелчок по ячейке полной
        таблицы); None — снять подсветку."""
        self.highlighted_field = header if header in self.fields else None
        for h, field in self.fields.items():
            field.set_highlight(h == self.highlighted_field)
            label = self.field_labels.get(h)
            if label is not None:
                font = label.font()
                font.setBold(h == self.highlighted_field)
                label.setFont(font)
        if self.highlighted_field is not None and self.form_scroll is not None:
            self.form_scroll.ensureWidgetVisible(self.fields[self.highlighted_field], 0, 0)

    def _field_focused(self, header: str) -> None:
        """Нажали в поле сайдбара: закончить серию набора (новый шаг Ctrl+Z) и подсветить столбец
        в окне полной таблицы."""
        self._break_merge()
        self.column_focused.emit(header)

    def _break_merge(self) -> None:
        """Закончить серию правок одного поля (набранное значение, отпущенный ползунок)."""
        if self.table is not None:
            self.table.break_merge()

    def _current_values_changed(self, header: str) -> None:
        """Правка значения текущей записи: обновить кадры, шкалу, крестик или пересчитать с новым rim
        (или с новым значением настройки, которая берётся из колонки таблицы: surface_row, fps и т. п.)."""
        t = self.table
        if header in (t.column("rec_name"), t.column("images_path_side")):
            self.open_record(self.i, self.number)
        elif header == t.column("rim"):
            if self.rim_slider is not None and not self.rim_slider.isSliderDown():
                self._sync_rim_slider()
            self.rim_timer.start()  # пересчёт после паузы
        elif header.lower() in self._setting_columns():  # заполнили surface_row / fps / ... — расчёт оживает
            self.rim_timer.start()  # пересчёт после паузы (как после правки rim)
        elif header in (t.column("start_frame"), t.column("fin_frame")):
            self.draw()
            self._prefetch()
        elif header in (t.column("cx"), t.column("cy")) and self.frames is not None:
            record = t.record(self.i)
            self.view.set_center(record.cx, record.cy)

    def _setting_columns(self) -> set[str]:
        """Колонки таблицы (в нижнем регистре), из которых берутся числовые настройки:
        FPS = "fps", SURFACE_ROW = "surface_row"."""
        values = (getattr(self.settings, name, None)
                  for name in ("FPS", "SCALE_MM_PER_PX", "SURFACE_ROW", "BACKGROUND_FRAME"))
        return {value.strip().lower() for value in values if isinstance(value, str)}

    def _sync_rim_slider(self) -> None:
        """Ползунок rim — по значению rim выделенных записей."""
        header = self.table.column("rim") if self.table is not None else None
        if self.rim_slider is None or header is None or not self.selected:
            return
        values = [self.table.value(i, header) for i in self.selected]
        if isinstance(values[0], (int, float)) and all(same_value(v, values[0]) for v in values):
            self.rim_slider.blockSignals(True)
            self.rim_slider.setValue(rim_to_slider(values[0]))
            self.rim_slider.blockSignals(False)

    def _rim_slider_moved(self, position: int) -> None:
        """Ползунок rim сдвинут: rim выделенных записей (две значащие цифры); весь сдвиг — один шаг отмены."""
        if self.table is not None:
            self.set_value(self.table.column("rim"), slider_to_rim(position), merge="rim")

    def _set_frame_column(self, key: str) -> None:
        """«Начало / конец = этот кадр»: start_frame или fin_frame текущей записи = номер текущего файла."""
        header = self.table.column(key) if self.table is not None else None
        if header is None or not self.count:
            return
        self.set_value(header, self.number, [self.i])
        record = self.table.record(self.i)
        if record and record.start_frame and record.fin_frame and record.fin_frame < record.start_frame:
            self.message.emit("Внимание: начало диапазона позже конца")

    def _cancel_marking(self) -> None:
        """Esc: отменить «центр затравки», «размер бэга» и «строку воды»."""
        self.center_button.setChecked(False)
        self.bag_button.setChecked(False)
        self._end_pick()

    def _center_mode(self, on: bool) -> None:
        """Режим «центр затравки»: курсор-крестик; следующий щелчок по кадру задаёт c_x, c_y."""
        if on:
            self._end_pick()
            self.bag_button.setChecked(False)
            self.message.emit("Щёлкните по кадру в центре затравки (Esc — отмена)")
        self.view.viewport().setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.ArrowCursor)

    def _bag_mode(self, on: bool) -> None:
        """Режим «размер бэга»: четыре щелчка по кадру; выключение до четвёртой точки — отмена разметки."""
        if on:
            try:
                scale = record_setting(self.table.record(self.i), self.settings, "SCALE_MM_PER_PX")
                if not math.isfinite(scale) or scale <= 0:
                    raise ValueError("масштаб должен быть положительным числом")
            except (AttributeError, ValueError, TypeError) as error:
                self.bag_button.setChecked(False)
                self.message.emit(f"Размер бэга не измерить: {error}")
                return
            self._end_pick()
            self.center_button.setChecked(False)
            self.bag_points = []
            self.view.set_bag([])
            self.message.emit(f"Размер бэга, точка 1 из 4: {BAG_STEPS[0]} (Esc — отмена)")
        elif len(self.bag_points) < 4:
            self.bag_points = []
            self.view.set_bag([])
        self.view.viewport().setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.ArrowCursor)

    def _bag_click(self, x: float, y: float) -> None:
        """Очередная точка разметки бэга: вторая — на вертикали первой, четвёртая — на горизонтали третьей.
        После четвёртой — высота и длина в мм и номер кадра в таблицу (недостающие колонки добавляются)."""
        try:
            scale = record_setting(self.table.record(self.i), self.settings, "SCALE_MM_PER_PX")
            if not math.isfinite(scale) or scale <= 0:
                raise ValueError("масштаб должен быть положительным числом")
        except (AttributeError, ValueError, TypeError) as error:
            self.bag_button.setChecked(False)
            self.message.emit(f"Размер бэга не измерить: {error}")
            return
        points = self.bag_points
        if len(points) == 1:
            x = points[0][0]
        elif len(points) == 3:
            y = points[2][1]
        points.append((x, y))
        n = len(points)
        guide = ("vertical", points[0][0]) if n == 1 else ("horizontal", y) if n == 3 else None
        self.view.set_bag(points, guide)
        if n < 4:
            done = f"высота {abs(points[1][1] - points[0][1]) * scale:.2f} мм; " if n >= 2 else ""
            self.message.emit(f"Размер бэга, точка {n + 1} из 4: {done}{BAG_STEPS[n]} (Esc — отмена)")
            return
        values = {"bag_height": round(abs(points[1][1] - points[0][1]) * scale, 2),
                  "bag_length": round(abs(points[3][0] - points[2][0]) * scale, 2), "bag_frame": self.number}
        missing = [key for key in values if self.table.column(key) is None]
        with self.table.batch():  # новые колонки и три значения — один шаг отмены
            for key in missing:  # колонки, которых в таблице нет, появятся при сохранении
                self.add_column(COLUMN_NAMES[key][0], BAG_COLUMNS[key])
            for key, value in values.items():
                self.set_value(self.table.column(key), value, [self.i])
        self.bag_button.setChecked(False)
        self.draw()  # подпись «бэг: …» над кадром
        self.message.emit(f"Бэг: высота {values['bag_height']} мм, длина {values['bag_length']} мм (кадр {self.number}) "
                          "— в таблицу по «Сохранить» (Ctrl+S)")

    def _bag_text(self) -> str:
        """Подпись размера бэга текущей записи из таблицы («» — не измерен)."""
        height, length, frame = (self.table.value(self.i, c) if c else None
                                 for c in (self.table.column(key) for key in BAG_COLUMNS))
        if height is None and length is None:
            return ""
        text = f"бэг: высота {format_value(height) or '—'} мм, длина {format_value(length) or '—'} мм"
        return text + (f" (кадр {format_value(frame)})" if frame is not None else "")

    def _pick_setting(self, name: str) -> None:
        """Кнопка «по кадру» у значения настроек: следующий щелчок по кадру задаст SURFACE_ROW —
        в settings.py (там число) или в колонку таблицы, имя которой записано в настройке."""
        if name != "SURFACE_ROW":
            return
        if self.frames is None:
            self.message.emit("Кадры не открыты — SURFACE_ROW по кадру не задать")
            return
        self.center_button.setChecked(False)  # их обработчики снимут перекрестие; ниже поставим своё
        self.bag_button.setChecked(False)
        self.pick_mode = True
        self.view.viewport().setCursor(Qt.CursorShape.CrossCursor)
        settings, _ = self.params.working()
        value = getattr(settings, "SURFACE_ROW", None)
        where = f"колонку «{value}» таблицы" if isinstance(value, str) else "settings.py"
        self.message.emit(f"Щёлкните по кадру: строка станет SURFACE_ROW — в {where} (Esc — отмена)")

    def _surface_clicked(self, y: float) -> None:
        """Щелчок в режиме «строка воды»: y кадра (px с 1) -> SURFACE_ROW — в settings.py (если там число)
        или в колонку таблицы, имя которой записано в SURFACE_ROW (только текущая запись)."""
        self._end_pick()
        row = int(round(y))
        if self.frames is not None:
            row = min(max(row, 1), self.frames.height)
        self.view.set_surface(row)
        settings, _ = self.params.working()
        value = getattr(settings, "SURFACE_ROW", None)
        if isinstance(value, str):  # у каждой записи своё значение — в колонку таблицы
            header = value.strip()
            if not header:
                self.message.emit("SURFACE_ROW — пустое имя колонки: впишите его в настройках")
                return
            header = next((h for h in self.table.headers if h.lower() == header.lower()), header)
            with self.table.batch():  # новая колонка и значение — один шаг отмены
                if header not in self.table.headers:
                    self.add_column(header, SURFACE_DESCRIPTION)
                self.set_value(header, row, rows=[self.i])
            self.message.emit(f"{header} = {row} у записи {self.table.name(self.i)} — "
                              "в таблицу по «Сохранить» (Ctrl+S)")
        else:  # одно значение на эксперимент — в настройки
            self.params.set_text("settings", "SURFACE_ROW", str(row))
            self.message.emit(f"SURFACE_ROW = {row} — в настройки по «Сохранить» (Ctrl+S)")

    def _end_pick(self) -> None:
        """Закончить режим «строка воды» (щёлкнули по кадру или Esc): курсор — обычный."""
        if self.pick_mode:
            self.pick_mode = False
            self.view.viewport().setCursor(Qt.CursorShape.ArrowCursor)

    def _frame_clicked(self, x: float, y: float) -> None:
        """Щелчок по кадру: «строка воды» — SURFACE_ROW; «размер бэга» — очередная точка; «центр затравки» —
        c_x, c_y выделенных записей (px с 1, целые)."""
        if self.pick_mode:
            self._surface_clicked(y)
            return
        if self.bag_button.isChecked():
            self._bag_click(x, y)
            return
        if not self.center_button.isChecked():
            return
        cx, cy = round(x), round(y)
        with self.table.batch():  # c_x и c_y — один шаг отмены
            self.set_value(self.table.column("cx"), cx)
            self.set_value(self.table.column("cy"), cy)
        self.center_button.setChecked(False)
        self.message.emit(f"Центр затравки: {self.table.column('cx')} = {cx}, {self.table.column('cy')} = {cy}")

    # ------------------------------------------------------------------ кадры

    @property
    def count(self) -> int:
        """Число файлов (кадров) текущей записи."""
        return len(self.frames) if self.frames is not None else 0

    def open_record(self, i: int, number: int | None = None) -> None:
        """Открыть запись i: её кадры (на кадре number, по умолчанию — начало диапазона), капли MATLAB."""
        self.stop_slideshow()
        self._end_pick()
        self.i = i
        self.frames, self.frames_error, self.matlab = None, "", None
        self.matlab_file = None
        self.saved, self.saved_key = None, None
        self.bag_button.setChecked(False)
        self.bag_points = []
        self.view.set_bag([])
        self.view.set_surface(None)
        self.frame_cache.clear()
        record = self.table.record(i)
        if record is None:
            self.frames_error = "в таблице не задан rec_name или images_path_side"
        else:
            try:
                self.frames = files.Frames(record.images_dir(Path(self.settings.IMAGES_DIR)))
            except Exception as error:  # нет папки, нет картинок — окно не закрывается
                self.frames_error = str(error)
            self.matlab = self._load_matlab(record)
        if number is None:
            number = record.start_frame if record is not None and record.start_frame else 1
        self.number = min(max(number, 1), max(self.count, 1))
        self._configure_computer()
        self.draw()
        self._prefetch()

    def _load_matlab(self, record: Record) -> tuple[list[np.ndarray], list[np.ndarray]] | None:
        """Капли MATLAB записи по кадрам (если задан MATLAB_RESULTS_DIR и там есть particles.mat)."""
        folder = getattr(self.settings, "MATLAB_RESULTS_DIR", None)
        if not folder:
            return None
        path = record.st1_dir(Path(folder)) / "particles.mat"
        try:
            stamp = path.stat().st_mtime_ns
            centers, radii, _, _ = files.load_particles(path.parent)
            self.matlab_file = path, stamp
        except FileNotFoundError:
            return None
        except Exception:
            log.exception("Не удалось прочитать капли MATLAB")
            return None
        return centers, radii

    def _matlab_at(self, number: int) -> tuple[np.ndarray, np.ndarray] | None:
        """Капли MATLAB на кадре number, если показ включён и у MATLAB столько же кадров, сколько в диапазоне."""
        record = self.table.record(self.i) if self.table is not None else None
        if self.matlab is None or not self.show_matlab or record is None or not record.has_frames:
            return None
        centers, radii = self.matlab
        k = number - record.start_frame
        if not 0 <= k < len(centers) or self._alignment(self.matlab_file, record, len(centers)) is None:
            return None
        return centers[k], radii[k]

    def _alignment(self, key: tuple[Path, int], record: Record, count: int) -> bool | None:
        """True — диапазон подтверждён, False — старый файл без метаданных, None — диапазон не совпал."""
        if not record.has_frames or count != record.fin_frame - record.start_frame + 1:
            return None
        bounds = record.start_frame, record.fin_frame
        saved = files.particle_frames(key[0])
        if saved is None:
            return False if self.legacy_ranges.setdefault(key, self._original_range(self.i)) == bounds else None
        names = tuple(p.name for p in self.frames.paths[bounds[0] - 1:bounds[1]])
        return True if saved == (*bounds, names) else None

    def _configure_computer(self) -> None:
        """Передать расчёту параметры текущей записи (при смене rim или порогов посчитанное забывается).
        Если настройка задана колонкой таблицы, а в строке записи числа нет (например, surface_row),
        расчёт отключается, причина — в compute_error: окно не падает и показывает исходный кадр."""
        record = self.table.record(self.i) if self.table is not None and self.i >= 0 else None
        self.compute_error = ""
        self.can_compute = self.frames is not None and record is not None and record.rim is not None
        if not self.can_compute:
            self.computer.cancel()
            return
        s, t = self.settings, self.thresholds
        try:
            background = int(record_setting(record, s, "BACKGROUND_FRAME"))
            surface_row = int(record_setting(record, s, "SURFACE_ROW"))
        except (AttributeError, ValueError, TypeError) as error:  # настройка-колонка, а в строке пусто
            self.compute_error = f"Расчёт кадра невозможен: {error}"
            self.can_compute = False
            self.computer.cancel()
            return
        values = {name: getattr(t, name) for name in dir(t) if name.isupper()}
        self.computer.configure(str(record.images_dir(Path(s.IMAGES_DIR))), self.count,
                                background, record.rim, surface_row, s.ERASE_REGIONS, values)

    def recompute(self) -> None:
        """Пересчитать кадры текущей записи с текущими rim, настройками и порогами (после их правки — сам,
        с паузой). Если показан исходный кадр — переключиться на «без рима», чтобы было видно закрашенное."""
        self._configure_computer()
        if self.view_name == "frame" and self.can_compute:
            self.set_view("clean")
        else:
            self.draw()
            self._prefetch()

    def _frame(self, number: int) -> np.ndarray:
        """Исходный кадр number (несколько последних запоминаются)."""
        if number not in self.frame_cache:
            if len(self.frame_cache) >= 4:
                self.frame_cache.pop(next(iter(self.frame_cache)))
            self.frame_cache[number] = self.frames.gray(number)
        return self.frame_cache[number]

    def draw(self) -> None:
        """Показать текущий кадр в текущем виде; обновить подписи и шкалу."""
        self.waiting = False
        record = self.table.record(self.i) if self.table is not None and self.i >= 0 else None
        if self.frames is None:
            self.view.clear_frame()
            self.title.setText(self.table.name(self.i) if record is not None else "")
            self._set_info(f"Кадры не показать: {self.frames_error}", True)
            self._update_scale()
            return
        view, text, error = self.view_name, "", False
        try:
            frame = self._frame(self.number)
            compute_key = (self.number, view in PIV_VIEWS)
            result = None
            if view in COMPUTED_VIEWS and not self._computes(view):  # из результатов st1
                result, text = self._saved_at(self.number)
                error = result is None
            elif view in COMPUTED_VIEWS:
                if not self.can_compute:
                    text, error = self.compute_error or "Для этого вида нужен rim (поле справа)", True
                elif compute_key in self.computer.errors and not self.computer.ready(*compute_key):
                    text, error = f"Ошибка расчёта: {self.computer.errors[compute_key]}", True
                else:
                    result = self.computer.result(self.number, view in PIV_VIEWS)
                    if result is None:
                        text, self.waiting = "кадр считается…", True
            mm_per_px, fps, speed_error = self._speed_values(record, view)
            if speed_error and result is not None and view == "piv_matlab":  # вид 5 не построить — кадр как есть
                result, text, error = None, speed_error, True
            if view == "frame" and (self.compute_error or speed_error):
                text = " — ".join(part for part in (self.compute_error, speed_error) if part)
                error = True  # причина видна сразу на виде 1, не дожидаясь видов 2–5
            matlab = self._matlab_at(self.number) if view == "droplets" else None
            caption = self.view.show(
                view if result is not None else "frame", frame, result, matlab=matlab,
                arrow_scale=self.thresholds.PIV_PLOT_ARROW_SCALE, speed_max=self.thresholds.PIV_PLOT_SPEED_MAX,
                mm_per_px=mm_per_px, fps=fps, show_erased=self.show_bag)
            if matlab is not None and self._alignment(self.matlab_file, record, len(self.matlab[0])) is False:
                caption += " · у MATLAB диапазон файла не подтверждён"
            if result is not None and not self._computes(view):
                caption = f"{caption} · {text}" if text else caption
                text = f"из результатов st1 ({datetime.fromtimestamp(self.saved.modified):%d.%m.%Y %H:%M}): {caption}"
            text = text or caption
        except Exception as e:  # ошибка расчёта или чтения кадра — показать, окно не закрывать
            log.exception("Ошибка показа кадра")
            text, error = f"Ошибка: {e}", True
        self.view.set_center(record.cx, record.cy)
        self.title.setText(f"{record.name} — кадр {self.number} из {self.count} "
                           f"(файл {self.frames.paths[self.number - 1].name}) — {VIEWS[view]}")
        bag = self._bag_text()
        self._set_info(f"{text} — {bag}" if text and bag else text or bag, error)
        self._update_scale()

    def _speed_values(self, record: Record, view: str) -> tuple[float, float, str]:
        """Масштаб (мм/px) и кадры/с для подписи скорости — нужны только виду «PIV как в MATLAB».
        Если настройка-колонка пуста, возвращает 1.0 и причину: вид 5 не построить, остальные можно."""
        try:
            mm_per_px = record_setting(record, self.settings, "SCALE_MM_PER_PX")
            fps = record_setting(record, self.settings, "FPS")
        except (AttributeError, ValueError, TypeError) as error:
            return 1.0, 1.0, f"скорость не посчитать: {error}"
        return mm_per_px, fps, ""

    def _set_info(self, text: str, error: bool = False) -> None:
        """Подпись под заголовком: что на кадре (+ сколько посчитано в фоне); ошибки — красным."""
        self.info_text, self.info_error = text, error
        if self.computer.busy() and self.wanted:
            with_piv = self.view_name in PIV_VIEWS
            done = sum(self.computer.ready(n, with_piv) for n in self.wanted)
            text = f"{text} — в фоне посчитано {done} из {len(self.wanted)}" if text else \
                f"в фоне посчитано {done} из {len(self.wanted)}"
        self.info.setText(text)
        self.info.setStyleSheet("color: #c00000;" if error else "")

    def _update_scale(self) -> None:
        """Шкала кадров и подпись «кадр N из M»."""
        record = self.table.record(self.i) if self.table is not None and self.i >= 0 else None
        computed = set(self.computer.results) if self.can_compute else set()
        self.scale.set_state(self.count, self.number, record.start_frame if record else None,
                             record.fin_frame if record else None, computed)
        self.frame_label.setText(f"  кадр {self.number} из {self.count}" if self.count else "  нет кадров")

    def _prefetch(self) -> None:
        """Поставить в расчёт текущий кадр, а когда он готов, — LOOKAHEAD следующих и весь диапазон записи
        (пока текущий не готов, кадры впрок не мешают ему считаться)."""
        self.wanted, self.rest_pending = [], False
        if not self.can_compute or not self._computes(self.view_name):
            return
        n, record, with_piv = self.number, self.table.record(self.i), self.view_name in PIV_VIEWS
        if not self.computer.ready(n, with_piv) and (n, with_piv) not in self.computer.errors:
            self.computer.cancel_waiting()
            self.computer.focus([n], with_piv)
            self.wanted, self.rest_pending = [n], True
            return
        wanted = [n, *range(n + 1, min(n + LOOKAHEAD, self.count) + 1)]
        if record.has_frames:
            first, last = max(record.start_frame, 1), min(record.fin_frame, self.count)
            wanted += [k for k in (*range(n + 1, last + 1), *range(first, n)) if first <= k <= last]
        self.wanted = list(dict.fromkeys(wanted))
        self.computer.focus(self.wanted, with_piv)

    def _poll(self) -> None:
        """Таймер: забрать посчитанные в фоне кадры; дождались текущего — нарисовать."""
        if not self.computer.collect(self.number):
            return
        key = self.number, self.view_name in PIV_VIEWS
        ready = self.computer.ready(*key) or key in self.computer.errors
        if ready and self.rest_pending:
            self._prefetch()  # текущий готов — теперь кадры впрок
        if self.waiting and ready:
            self.draw()
        else:
            self._update_scale()
            self._set_info(self.info_text, self.info_error)

    def go(self, number: int) -> None:
        """Показать кадр number (номер файла, с 1)."""
        if not self.count:
            return
        number = min(max(int(number), 1), self.count)
        if number != self.number:
            if self.bag_button.isChecked():
                self.bag_button.setChecked(False)
                self.message.emit("Разметка бэга отменена при переходе на другой кадр")
            self.number = number
            self.draw()
            self._prefetch()

    def step(self, direction: int) -> None:
        """Кадр назад (−1) или вперёд (+1). Если стрелку держат, а кадр ещё считается, — не убегать вперёд."""
        self.stop_slideshow()
        if self.waiting and time.monotonic() - self.last_step < HOLD_STEP_S:
            return
        self.last_step = time.monotonic()
        self.go(self.number + direction)

    def _computes(self, view: str) -> bool:
        """Нужно ли для вида view считать кадр (нет — исходный кадр или вид берётся из результатов st1)."""
        return view in COMPUTED_VIEWS and not (self.source == "file" and view in SAVED_VIEWS)

    def _source_changed(self) -> None:
        """Переключатель «Капли и PIV»: считать или брать из результатов st1."""
        self.source = self.source_box.currentData()
        self.draw()
        self._prefetch()

    def _saved_at(self, number: int) -> tuple[FrameResult | None, str]:
        """Кадр number из готовых результатов st1 текущей записи — или (None, почему его нет).
        Результаты перечитываются, если файл с тех пор записан заново (например, после запуска st1)."""
        record = self.table.record(self.i)
        path = record.st1_dir(Path(self.settings.OUTPUT_DIR)) / "particles.mat"
        if not path.exists():
            return None, "У записи нет результатов st1 — запустите st1 (вкладка «Запуск») или выберите «считать»"
        key = (path, path.stat().st_mtime_ns)
        piv_path = path.with_name("PIV_output_filtered_arr.mat")
        cache_key = (*key, piv_path.stat().st_mtime_ns if piv_path.is_file() else None)
        if cache_key != self.saved_key:
            self.saved_key, self.saved, self.saved_error = cache_key, None, ""
            try:
                self.saved = SavedResults(path.parent)
            except Exception as error:  # файл испорчен или не того вида — сказать, окно не закрывать
                log.exception("Не удалось прочитать результаты st1")
                self.saved_error = f"Не удалось прочитать результаты st1: {error}"
        if self.saved is None:
            return None, self.saved_error
        verified = self._alignment(key, record, len(self.saved))
        if verified is None:
            return None, (f"Результаты st1 посчитаны для другого диапазона кадров (в них {len(self.saved)} кадров) — "
                          "запустите st1 заново или выберите «считать»")
        k = number - record.start_frame + 1
        if not 1 <= k <= len(self.saved):
            return None, "Кадр вне диапазона записи — в результатах st1 его нет"
        return self.saved.result(k, record.start_frame), "" if verified else "диапазон файла не подтверждён"

    def set_view(self, view: str) -> None:
        """Вид кадра: frame, clean, droplets, piv, piv_matlab (клавиши 1–5)."""
        self.view_name = view
        self.view_buttons[view].setChecked(True)
        self.draw()
        self._prefetch()

    def _matlab_toggled(self, on: bool) -> None:
        """Капли MATLAB показать / скрыть (клавиша M)."""
        self.show_matlab = on
        self.draw()

    def _bag_toggled(self, on: bool) -> None:
        """Удалённый бэг показать / скрыть (клавиша B, вид «капли»)."""
        self.show_bag = on
        self.draw()

    def toggle_slideshow(self) -> None:
        """Слайдшоу пуск / стоп (Пробел); с последнего кадра — с начала."""
        if self.slideshow_timer.isActive():
            self.stop_slideshow()
        elif self.count:
            if self.number >= self.count:
                self.go(1)
            self.slideshow_timer.start()
            self.play_button.setText("⏸ Стоп")

    def stop_slideshow(self) -> None:
        """Остановить слайдшоу."""
        self.slideshow_timer.stop()
        self.play_button.setText("▶ Слайдшоу")

    def _slideshow_step(self) -> None:
        """Шаг слайдшоу: следующий кадр, если он готов (иначе ждём); в конце записи — стоп."""
        following = self.number + 1
        if following > self.count:
            self.stop_slideshow()
            return
        if (self._computes(self.view_name) and self.can_compute and self.computer.parallel
                and following not in self.computer.errors
                and not self.computer.ready(following, self.view_name in PIV_VIEWS)):
            return  # следующий кадр ещё считается в фоне — ждём
        self.go(following)

    def shutdown(self) -> None:
        """Окно закрывается: остановить таймеры и фоновый расчёт, закрыть окно полной таблицы."""
        for timer in (self.poll_timer, self.slideshow_timer, self.rim_timer, self.params_timer):
            timer.stop()
        if self.table_editor is not None:
            self.table_editor.close()
        self.computer.shutdown()
