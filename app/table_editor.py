"""Окно полной таблицы записей: все записи и колонки, правка ячеек, новые колонки, растягивание значений.

Открывается с вкладки «Записи» кнопкой «Полная таблица…» (Ctrl+T) — как дополнительный инструмент:
обычная работа с полями одной записи остаётся справа на «Записях». Правки здесь идут в ту же таблицу
(lib/common/table_edit.py): значения, несохранённые правки, отмена и сохранение — общие; файл xlsx меняется
только по Ctrl+S (кнопка «Сохранить» в окне приложения тоже пишет эту таблицу).

Что можно:
* менять любую ячейку двойным щелчком или набором с клавиатуры (запятая — тоже десятичный знак);
* добавлять колонки: кнопка «Добавить колонку…», у новой колонки есть имя и описание (2-я строка таблицы);
* растягивать значения как в Excel: выделить ячейки и потянуть за синий квадратик в правом нижнем углу
  выделения вниз, вверх, вправо или влево — значения крайней строки (столбца) выделения уходят на строки
  (столбцы), до которых дотянули; то же с клавиатуры: Ctrl+D — от верхней строки выделения вниз (одна
  ячейка — до конца таблицы), Ctrl+R — от левого столбца вправо. Если во всём выделении заполнена одна
  ячейка, её значение идёт на всё выделение. Delete очищает выделенные ячейки;
* отменять и повторять правки по шагам (Ctrl+Z, Ctrl+Y приложения): одна правка ячейки, несколько ячеек
  сразу или добавленная колонка — один шаг; «Вернуть как в файлах» забывает все правки сразу (с подтверждением);
* скрывать ненужные столбцы: «Столбцы…» — галочки у всех столбцов, или правая кнопка на заголовке —
  «Скрыть столбец» / «Показать все столбцы». Данные в скрытых столбцах не меняются, скрытие остаётся
  до конца работы приложения;
* видеть несохранённые правки жёлтым, как в сайдбаре; у изменённой ячейки в подсказке — значение из файла.

Связь с сайдбаром ненавязчивая: щелчок в поле справа подсвечивает его столбец здесь; щелчок по ячейке
здесь подсвечивает поле этой колонки справа и прокручивает сайдбар к нему (значения и правки при этом
не меняются).
"""

from typing import Any

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QDialog, QDialogButtonBox,
                               QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QMessageBox,
                               QPushButton, QRubberBand, QScrollArea, QStyledItemDelegate, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from lib.common.table_edit import format_value, is_empty

CHANGED_COLOR = QColor("#fff1b8")  # несохранённая правка — как в сайдбаре
HIGHLIGHT_HEADER_COLOR = QColor("#dbe8fa")  # заголовок столбца, выбранного в сайдбаре
HIGHLIGHT_OVERLAY = QColor(47, 111, 208, 26)  # бледная заливка его ячеек
HANDLE_STYLE = "background: #2f6fd0; border: 1px solid #ffffff;"
MIN_COLUMN_WIDTH, MAX_COLUMN_WIDTH = 70, 260  # ширины столбцов после подгонки по содержимому


class ColumnHighlightDelegate(QStyledItemDelegate):
    """Бледная подсветка столбца, выбранного в сайдбаре (column; −1 — никакого)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.column = -1

    def paint(self, painter: Any, option: Any, index: Any) -> None:
        """Обычная ячейка, поверх — полупрозрачная заливка, если это столбец подсветки."""
        super().paint(painter, option, index)
        if index.column() == self.column:
            painter.fillRect(option.rect, HIGHLIGHT_OVERLAY)


class FillHandle(QWidget):
    """Синий квадратик в правом нижнем углу выделения: потянуть — растянуть значения (как в Excel).
    Источник — крайняя строка (столбец) выделения с противоположной стороны: тянем вниз — верхняя строка,
    вверх — нижняя, вправо — левый столбец, влево — правый."""

    def __init__(self, grid: "TableGrid") -> None:
        super().__init__(grid.viewport())
        self.grid = grid
        self.dragging = False
        self.setFixedSize(9, 9)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setStyleSheet(HANDLE_STYLE)
        self.setToolTip("Потяните вниз, вверх, вправо или влево, чтобы растянуть значения выделения")
        self.hide()

    def mousePressEvent(self, event: Any) -> None:
        """Начало растягивания (если есть выделение)."""
        if event.button() == Qt.MouseButton.LeftButton:
            self.dragging = self.grid.fill_start()

    def mouseMoveEvent(self, event: Any) -> None:
        """Пока тянут — показать, какие строки или столбцы будут заполнены."""
        if self.dragging:
            self.grid.fill_preview(self._point(event))

    def mouseReleaseEvent(self, event: Any) -> None:
        """Отпустили — растянуть значения до строки (столбца) под курсором."""
        if not self.dragging:
            return
        self.dragging = False
        self.grid.fill_finish(self._point(event))

    def _point(self, event: Any) -> QPoint:
        """Точка события в координатах таблицы (не квадратика)."""
        return self.mapTo(self.grid.viewport(), event.position().toPoint())


class TableGrid(QTableWidget):
    """Таблица ячеек с маркером растягивания в углу выделения (как в Excel) и клавишей Delete."""

    fill_rows_requested = Signal(int, int, int, object)  # строка-источник, первая и последняя строки, столбцы
    fill_cols_requested = Signal(int, int, int, object)  # столбец-источник, первый и последний, строки
    delete_requested = Signal()  # Delete — очистить выделенные ячейки

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.handle = FillHandle(self)
        self.band = QRubberBand(QRubberBand.Shape.Rectangle, self.viewport())
        self.band.setStyleSheet("background: rgba(47, 111, 208, 40); border: 1px solid #2f6fd0;")
        self._anchor: tuple[int, int, int, int] | None = None  # выделение: верх, низ, лево, право
        self.itemSelectionChanged.connect(self.update_handle)
        self.currentCellChanged.connect(lambda *_: self.update_handle())
        self.horizontalScrollBar().valueChanged.connect(lambda _: self.update_handle())
        self.verticalScrollBar().valueChanged.connect(lambda _: self.update_handle())

    def resizeEvent(self, event: Any) -> None:
        """Окно изменило размер — маркер мог оказаться за краем."""
        super().resizeEvent(event)
        self.update_handle()

    def selected_bounds(self) -> tuple[int, int, int, int] | None:
        """Первая и последняя строки и первый и последний столбцы выделения; None — ничего не выделено."""
        indexes = self.selectionModel().selectedIndexes() if self.selectionModel() is not None else []
        if not indexes:
            return None
        rows = [index.row() for index in indexes]
        columns = [index.column() for index in indexes]
        return min(rows), max(rows), min(columns), max(columns)

    def update_handle(self) -> None:
        """Показать маркер у правого нижнего угла выделения (если угол виден и ячейка не правится)."""
        handle = self.handle
        if self.state() == QAbstractItemView.State.EditingState or self.selectionModel() is None or not self.rowCount():
            handle.hide()
            return
        indexes = [index for index in self.selectionModel().selectedIndexes()
                   if not self.isColumnHidden(index.column())]
        if indexes:
            rows = {index.row() for index in indexes}
            columns = {index.column() for index in indexes}
            bottom, right = max(rows), max(columns)
            visible = {c for c in range(min(columns), right + 1) if not self.isColumnHidden(c)}
            if len(indexes) != len(rows) * len(columns) or bottom - min(rows) + 1 != len(rows) or columns != visible:
                handle.hide()
                return
        else:
            current = self.currentIndex()
            if not current.isValid() or self.isColumnHidden(current.column()):
                handle.hide()
                return
            bottom, right = current.row(), current.column()
        rect = self.visualRect(self.model().index(bottom, right))
        point = QPoint(rect.right() + 1, rect.bottom() + 1)
        if not self.viewport().rect().contains(point):
            handle.hide()
            return
        handle.move(point.x() - 4, point.y() - 4)
        handle.show()
        handle.raise_()

    def _cell_at(self, point: QPoint) -> tuple[int, int]:
        """Строка и столбец под точкой; за краем таблицы — крайние (тянуть можно до конца)."""
        row, column = self.rowAt(point.y()), self.columnAt(point.x())
        if point.y() < 0:
            row = 0
        elif row < 0:
            row = self.rowCount() - 1
        if point.x() < 0:
            column = 0
        elif column < 0:
            column = self.columnCount() - 1
        return max(row, 0), max(column, 0)

    def _fill_target(self, point: QPoint) -> tuple[str, int] | None:
        """Куда тянет маркер: ("down"|"up"|"right"|"left", до какой строки или столбца); None — никуда."""
        if self._anchor is None:
            return None
        top, bottom, left, right = self._anchor
        row, column = self._cell_at(point)
        moves = [("down", row - bottom), ("up", top - row), ("right", column - right), ("left", left - column)]
        direction, extent = max(moves, key=lambda move: move[1])
        return (direction, row if direction in ("down", "up") else column) if extent > 0 else None

    def fill_start(self) -> bool:
        """Запомнить выделение для растягивания; False — нечего тянуть."""
        self._anchor = self.selected_bounds()
        return self._anchor is not None

    def fill_preview(self, point: QPoint) -> None:
        """Показать рамкой, какие строки или столбцы будут заполнены при отпускании."""
        target = self._fill_target(point)
        if target is None:
            self.band.hide()
            return
        top, bottom, left, right = self._anchor
        direction, position = target
        if direction in ("down", "up"):
            top, bottom = (top, position) if direction == "down" else (position, bottom)
        else:
            left, right = (left, position) if direction == "right" else (position, right)
        x0 = self.columnViewportPosition(left)
        x1 = self.columnViewportPosition(right) + self.columnWidth(right)
        y0 = self.rowViewportPosition(top)
        y1 = self.rowViewportPosition(bottom) + self.rowHeight(bottom)
        rect = QRect(QPoint(x0, y0), QPoint(x1 - 1, y1 - 1)) & self.viewport().rect()
        if rect.isValid():
            self.band.setGeometry(rect)
            self.band.show()
        else:
            self.band.hide()

    def fill_finish(self, point: QPoint) -> None:
        """Отпустили маркер: сообщить, какие строки или столбцы заполнить значениями крайней линии."""
        self.band.hide()
        if self._anchor is None:
            return
        target = self._fill_target(point)
        top, bottom, left, right = self._anchor
        self._anchor = None
        if target is None:
            return
        direction, position = target
        if direction == "down":
            self.fill_rows_requested.emit(top, bottom + 1, position, list(range(left, right + 1)))
        elif direction == "up":
            self.fill_rows_requested.emit(bottom, position, top - 1, list(range(left, right + 1)))
        elif direction == "right":
            self.fill_cols_requested.emit(left, right + 1, position, list(range(top, bottom + 1)))
        else:
            self.fill_cols_requested.emit(right, position, left - 1, list(range(top, bottom + 1)))

    def keyPressEvent(self, event: Any) -> None:
        """Delete — очистить выделенные ячейки (пока ячейка правится, Delete работает в поле)."""
        if event.key() == Qt.Key.Key_Delete and self.state() != QAbstractItemView.State.EditingState:
            self.delete_requested.emit()
            return
        super().keyPressEvent(event)

    def closeEditor(self, editor: QWidget, hint: Any) -> None:
        """Закончилась правка ячейки — снова показать маркер растягивания."""
        super().closeEditor(editor, hint)
        self.update_handle()


class AddColumnDialog(QDialog):
    """Имя и описание новой колонки таблицы (описание — во 2-ю строку xlsx, необязательно)."""

    def __init__(self, headers: list[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.existing = set(headers)
        self.setWindowTitle("Новая колонка")
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("например, ustar")
        self.description_edit = QLineEdit()
        self.description_edit.setPlaceholderText("например, «скорость, м/с» — необязательно")
        self.error = QLabel()
        self.error.setStyleSheet("color: #c00000;")
        form = QFormLayout()
        form.addRow("Имя колонки:", self.name_edit)
        form.addRow("Описание:", self.description_edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.error)
        layout.addWidget(buttons)

    def _accept(self) -> None:
        """Проверить имя (не пустое и не занятое) и закрыть с согласием."""
        name = self.values()[0]
        if not name:
            self.error.setText("Имя колонки не может быть пустым")
        elif name in self.existing:
            self.error.setText(f"Колонка {name} уже есть")
        else:
            self.accept()

    def values(self) -> tuple[str, str]:
        """Имя и описание как набраны (без пробелов по краям)."""
        return self.name_edit.text().strip(), self.description_edit.text().strip()


class ColumnsDialog(QDialog):
    """Какие столбцы таблицы показывать: флажок у каждого имени (снятый — столбец скрыт).

    headers — все столбцы таблицы по порядку; hidden — какие из них сейчас скрыты.
    """

    def __init__(self, headers: list[str], hidden: set[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Столбцы таблицы")
        self.boxes: dict[str, QCheckBox] = {}
        content = QWidget()
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, 0, 0)
        for header in headers:
            box = QCheckBox(header)
            box.setChecked(header not in hidden)
            self.boxes[header] = box
            column.addWidget(box)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        show_all = buttons.addButton("Показать все", QDialogButtonBox.ButtonRole.ResetRole)
        show_all.clicked.connect(self._check_all)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Отметьте столбцы, которые показывать:"))
        layout.addWidget(scroll, 1)
        layout.addWidget(buttons)
        self.resize(340, min(560, 120 + 24 * len(headers)))

    def _check_all(self) -> None:
        """Отметить все столбцы."""
        for box in self.boxes.values():
            box.setChecked(True)

    def hidden_columns(self) -> set[str]:
        """Столбцы со снятой галочкой — их скрыть."""
        return {header for header, box in self.boxes.items() if not box.isChecked()}


class TableEditor(QDialog):
    """Окно полной таблицы (см. описание модуля). page — RecordsPage: таблица, правки, отмена и
    сохранение — общие с вкладкой «Записи»."""

    def __init__(self, page: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent if parent is not None else page)
        self.page = page
        self.headers: list[str] = []
        self.hidden: set[str] = set()  # скрытые столбцы (данные в них не меняются)
        self.highlighted: str | None = None
        self._shown_headers: list[str] = []
        self._updating = False  # сейчас таблицу заполняем мы сами — itemChanged не правка
        self._needs_refresh = False
        self.setModal(False)
        self.setSizeGripEnabled(True)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.resize(1250, 720)
        self._build()
        page.cells_changed.connect(self.cells_updated)
        page.table_reloaded.connect(self.refresh)
        page.column_focused.connect(self.highlight_column)
        page.message.connect(self.status.setText)
        self.refresh()

    # ------------------------------------------------------------------ разметка

    def _build(self) -> None:
        """Кнопки, таблица и строка состояния."""
        def button(text: str, slot: Any, tip: str = "") -> QPushButton:
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda checked=False: slot())
            return b

        self.undo_button = button("↶ Отменить", self.undo, "Отменить последнюю правку (шаг за шагом)")
        self.redo_button = button("↷ Повторить", self.redo, "Повторить отменённую правку")
        self.add_button = button("Добавить колонку…", self.add_column,
                                 "Новая колонка таблицы: имя и описание (2-я строка xlsx)")
        self.columns_button = button("Столбцы…", self.choose_columns,
                                     "Скрыть или показать столбцы таблицы (данные в скрытых не меняются)")
        self.fill_button = button("Растянуть вниз (Ctrl+D)", self.fill_down,
                                  "Выделить ячейку или строки: значение верхней строки выделения — на все его "
                                  "строки;\nесли во всём выделении заполнена одна ячейка — оно на всё выделение; "
                                  "одна ячейка — до конца таблицы.")
        self.fill_right_button = button("Растянуть вправо (Ctrl+R)", self.fill_right,
                                        "Выделить столбцы: значение левого столбца выделения — на столбцы правее;\n"
                                        "если во всём выделении заполнена одна ячейка — оно на всё выделение.")
        self.revert_button = button("Вернуть как в файлах", self.revert,
                                    "Забыть все несохранённые правки таблицы (в отличие от отмены — сразу все)")
        self.changes_label = QLabel()
        self.status = QLabel()
        self.status.setStyleSheet("color: #707070;")
        self.status.setWordWrap(True)
        row = QHBoxLayout()
        for b in (self.undo_button, self.redo_button, self.add_button, self.columns_button, self.fill_button,
                  self.fill_right_button, self.revert_button):
            row.addWidget(b)
        row.addSpacing(12)
        row.addWidget(self.changes_label)
        row.addStretch(1)
        hint = QLabel("Двойной щелчок — правка ячейки. Выделите ячейки (Shift+стрелки или Shift+щелчок) и "
                      "потяните синий квадратик в правом нижнем углу выделения (вниз, вверх, вправо или влево) — "
                      "как в Excel; Delete — очистить.")
        hint.setStyleSheet("color: #707070;")
        hint.setWordWrap(True)

        self.grid = TableGrid()
        self.grid.setAlternatingRowColors(True)
        self.grid.setWordWrap(False)
        self.grid.setSortingEnabled(False)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                  | QAbstractItemView.EditTrigger.EditKeyPressed
                                  | QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.grid.verticalHeader().setDefaultSectionSize(22)
        header = self.grid.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._header_menu)
        self.delegate = ColumnHighlightDelegate(self.grid)
        self.grid.setItemDelegate(self.delegate)
        self.grid.itemChanged.connect(self._item_changed)
        self.grid.currentCellChanged.connect(self._current_cell_changed)
        self.grid.fill_rows_requested.connect(self._fill_rows)
        self.grid.fill_cols_requested.connect(self._fill_cols)
        self.grid.delete_requested.connect(self.clear_selected)

        layout = QVBoxLayout(self)
        layout.addLayout(row)
        layout.addWidget(hint)
        layout.addWidget(self.grid, 1)
        layout.addWidget(self.status)
        for key, slot in ((QKeySequence("Ctrl+D"), self.fill_down), (QKeySequence("Ctrl+R"), self.fill_right),
                          (QKeySequence.StandardKey.Save, self.save)):
            QShortcut(QKeySequence(key), self).activated.connect(slot)

    # ------------------------------------------------------------------ обновление из таблицы

    def showEvent(self, event: Any) -> None:
        """Окно показано: перестроить, если таблицу меняли, пока оно было закрыто."""
        super().showEvent(event)
        if self._needs_refresh:
            self._rebuild()

    def refresh(self) -> None:
        """Перестроить таблицу из EditableTable (колонки, строки, отметки правок), сохранив прокрутку
        и текущую ячейку. Скрытое окно перестроится при показе."""
        if self.isHidden():
            self._needs_refresh = True
            return
        self._rebuild()

    def _rebuild(self) -> None:
        """Заполнить таблицу заново (refresh, когда окно уже открыто)."""
        table = self.page.table
        if self.grid.state() == QAbstractItemView.State.EditingState:
            QTimer.singleShot(200, self.refresh)  # не выбивать правку ячейки из-под рук
            return
        self._needs_refresh = False
        current = self.grid.currentIndex()
        keep_row = current.row() if current.isValid() else 0
        keep_header = (self.headers[current.column()]
                       if current.isValid() and 0 <= current.column() < len(self.headers) else None)
        hscroll = self.grid.horizontalScrollBar().value()
        vscroll = self.grid.verticalScrollBar().value()
        self._updating = True
        self.grid.blockSignals(True)
        try:
            self.headers = list(table.headers) if table is not None else []
            self.hidden &= set(self.headers)  # в другой таблице могли быть другие столбцы
            self.grid.setRowCount(0)
            self.grid.setColumnCount(0)
            self.grid.setColumnCount(len(self.headers))
            self.grid.setRowCount(len(table) if table is not None else 0)
            if self.headers:
                self.grid.setHorizontalHeaderLabels(self.headers)
            for column, header in enumerate(self.headers):
                item = self.grid.horizontalHeaderItem(column)
                if item is not None:
                    description = table.descriptions.get(header, "")
                    item.setToolTip(f"{header}\n{description}" if description else header)
            for i in range(self.grid.rowCount()):
                for column, header in enumerate(self.headers):
                    item = QTableWidgetItem()
                    self._decorate(item, i, header)
                    self.grid.setItem(i, column, item)
            if self.headers != self._shown_headers:
                self._set_widths()
                self._shown_headers = list(self.headers)
            if self.headers and self.grid.rowCount():
                row = min(max(keep_row, 0), self.grid.rowCount() - 1)
                column = self.headers.index(keep_header) if keep_header in self.headers else 0
                self.grid.setCurrentCell(row, column)
            self.grid.horizontalScrollBar().setValue(hscroll)
            self.grid.verticalScrollBar().setValue(vscroll)
        finally:
            self.grid.blockSignals(False)
            self._updating = False
        self._update_buttons()
        self.grid.update_handle()
        self._apply_hidden()  # скрытые столбцы остаются скрытыми, подсветка — по месту

    def _set_widths(self) -> None:
        """Ширины столбцов по содержимому (в разумных пределах); ручную правку ширин не трогает."""
        self.grid.resizeColumnsToContents()
        for column in range(self.grid.columnCount()):
            width = self.grid.columnWidth(column)
            self.grid.setColumnWidth(column, min(max(width + 8, MIN_COLUMN_WIDTH), MAX_COLUMN_WIDTH))

    def _decorate(self, item: QTableWidgetItem, i: int, header: str) -> None:
        """Текст, выравнивание, цвет и подсказка ячейки по значению таблицы."""
        table = self.page.table
        value = table.value(i, header)
        item.setText(format_value(value))
        numeric = isinstance(value, (int, float)) and not isinstance(value, bool)
        item.setTextAlignment((Qt.AlignmentFlag.AlignRight if numeric else Qt.AlignmentFlag.AlignLeft)
                              | Qt.AlignmentFlag.AlignVCenter)
        description = table.descriptions.get(header, "")
        if table.changed(i, header):
            item.setBackground(QBrush(CHANGED_COLOR))
            original = f"в файле: {format_value(table.original(i, header)) or 'пусто'}"
            item.setToolTip(f"{original}\n{description}" if description else original)
        else:
            item.setBackground(QBrush())
            item.setToolTip(description)

    def cells_updated(self, cells: list[tuple[int, str]]) -> None:
        """Обновить отдельные ячейки после правки в сайдбаре, отмены или растягивания."""
        table = self.page.table
        if table is None or self.isHidden():
            return
        self._updating = True
        try:
            for i, header in cells:
                if header not in self.headers or not 0 <= i < self.grid.rowCount():
                    self._updating = False
                    self.refresh()  # состав колонок или строк изменился — перестроить
                    return
                column = self.headers.index(header)
                item = self.grid.item(i, column)
                if item is None:
                    item = QTableWidgetItem()
                    self.grid.setItem(i, column, item)
                self._decorate(item, i, header)
        finally:
            self._updating = False
        self._update_buttons()
        self.grid.update_handle()

    # ------------------------------------------------------------------ правки

    def _item_changed(self, item: QTableWidgetItem) -> None:
        """Пользователь закончил правку ячейки: разобрать текст и записать в таблицу (ошибка — вернуть)."""
        table = self.page.table
        row, column = item.row(), item.column()
        if (self._updating or table is None or not 0 <= column < len(self.headers)
                or not 0 <= row < len(table)):
            return
        header = self.headers[column]
        try:
            value = table.parse(header, item.text())
        except ValueError as error:
            self.page.message.emit(str(error))
            self._updating = True
            self._decorate(item, row, header)
            self._updating = False
            return
        self.page.set_value(header, value, [row])

    def _current_cell_changed(self, row: int, column: int, *_: Any) -> None:
        """Щелчок или стрелки по таблице: подсветить поле этой колонки в сайдбаре."""
        if not self._updating and 0 <= column < len(self.headers):
            self.page.highlight_field(self.headers[column])

    def clear_selected(self) -> None:
        """Delete: очистить выделенные ячейки одной правкой."""
        indexes = self.grid.selectionModel().selectedIndexes()
        cells = [(index.row(), self.headers[index.column()], None) for index in indexes
                 if 0 <= index.column() < len(self.headers)]
        if not cells:
            return
        changed = self.page.apply_cells(cells)
        if changed:
            self.page.message.emit(f"Очищено ячеек: {changed}")

    def _selected_cells(self) -> list[tuple[int, int]]:
        """Координаты выделенных видимых ячеек по строкам и столбцам."""
        return sorted((index.row(), index.column()) for index in self.grid.selectionModel().selectedIndexes()
                      if not self.grid.isColumnHidden(index.column()))

    def fill_down(self) -> None:
        """Ctrl+D: значения верхней строки выделения (если во всём выделении заполнена одна ячейка — оно)
        на строки ниже; выделена одна ячейка или строка — до конца таблицы."""
        table = self.page.table
        selected = self._selected_cells()
        if table is None or not selected:
            self.page.message.emit("Сначала выделите ячейку или строки")
            return
        top, bottom = selected[0][0], selected[-1][0]
        targets = ([(i, c) for i in range(top, len(table)) for _, c in selected]
                   if top == bottom else selected)
        sources = [(i, c) for i, c in selected if not is_empty(table.value(i, self.headers[c]))]
        if len(sources) == 1:  # во всём выделении одно значение — оно на всё выделение
            row, column = sources[0]
            value = table.value(row, self.headers[column])
            cells = [(i, self.headers[c], value) for i, c in targets
                     if (i, c) != (row, column)]
        else:  # иначе каждая колонка — значениями верхней строки выделения
            first = {}
            for i, c in selected:
                first.setdefault(c, i)
            cells = [(i, self.headers[c], table.value(first[c], self.headers[c])) for i, c in targets
                     if i > first[c] and not is_empty(table.value(first[c], self.headers[c]))]
        if cells:
            self.page.apply_cells(cells)
        else:
            self.page.message.emit("Растягивать нечего: в выделении нет значений")

    def fill_right(self) -> None:
        """Ctrl+R: значения левого столбца выделения (если во всём выделении заполнена одна ячейка — оно)
        на столбцы правее; в одном столбце растягивать некуда."""
        table = self.page.table
        selected = self._selected_cells()
        if table is None or not selected:
            self.page.message.emit("Сначала выделите ячейки")
            return
        if len({c for _, c in selected}) < 2:
            self.page.message.emit("Выделите столбцы правее — растягивать вправо некуда")
            return
        sources = [(i, c) for i, c in selected if not is_empty(table.value(i, self.headers[c]))]
        if len(sources) == 1:  # во всём выделении одно значение — оно на всё выделение
            row, column = sources[0]
            value = table.value(row, self.headers[column])
            cells = [(i, self.headers[c], value) for i, c in selected
                     if (i, c) != (row, column)]
        else:  # иначе каждая строка — значениями левого столбца выделения
            first = {}
            for i, c in selected:
                first.setdefault(i, c)
            cells = [(i, self.headers[c], table.value(i, self.headers[first[i]])) for i, c in selected
                     if c > first[i] and not is_empty(table.value(i, self.headers[first[i]]))]
        if cells:
            self.page.apply_cells(cells)
        else:
            self.page.message.emit("Растягивать нечего: в выделении нет значений")

    def _fill_rows(self, source: int, first: int, last: int, columns: object) -> None:
        """Маркер отпущен по вертикали: значения строки source — на строки first…last."""
        headers = [self.headers[column] for column in columns
                   if 0 <= column < len(self.headers) and not self.grid.isColumnHidden(column)]
        self.page.fill_down(source, list(range(first, last + 1)), headers)

    def _fill_cols(self, source: int, first: int, last: int, rows: object) -> None:
        """Маркер отпущен по горизонтали: значения столбца source — на столбцы first…last."""
        if not 0 <= source < len(self.headers) or self.grid.isColumnHidden(source):
            return
        headers = [self.headers[column] for column in range(first, last + 1)
                   if 0 <= column < len(self.headers) and not self.grid.isColumnHidden(column)]
        self.page.fill_right(self.headers[source], headers, list(rows))

    def add_column(self) -> None:
        """«Добавить колонку…»: спросить имя и описание, добавить колонку в таблицу."""
        dialog = AddColumnDialog(self.headers, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name, description = dialog.values()
        if self.page.add_column(name, description):
            self.page.message.emit(f"Колонка {name} добавлена — в таблицу по Ctrl+S")
            self.highlight_column(name)

    def choose_columns(self) -> None:
        """«Столбцы…»: отметить, какие столбцы показывать (данные в скрытых не меняются)."""
        dialog = ColumnsDialog(self.headers, self.hidden, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.hidden = dialog.hidden_columns()
            self._apply_hidden()
            self._update_buttons()

    def hide_columns(self, headers: set[str]) -> None:
        """Скрыть столбцы (правая кнопка на заголовке); данные в них не меняются."""
        self.hidden.update(headers)
        self._apply_hidden()
        self._update_buttons()

    def show_all_columns(self) -> None:
        """Показать все столбцы (в том числе скрытые)."""
        self.hidden.clear()
        self._apply_hidden()
        self._update_buttons()

    def _header_menu(self, position: QPoint) -> None:
        """Правая кнопка на заголовке: скрыть этот столбец или показать все."""
        header = self.grid.horizontalHeader()
        column = header.logicalIndexAt(position)
        menu = QMenu(self)
        if 0 <= column < len(self.headers):
            name = self.headers[column]
            menu.addAction(f"Скрыть столбец «{name}»", lambda: self.hide_columns({name}))
        menu.addAction("Показать все столбцы", self.show_all_columns)
        menu.exec(header.mapToGlobal(position))

    def _apply_hidden(self) -> None:
        """Скрыть или показать столбцы по self.hidden (номера столбцов при этом не меняются)."""
        for column, header in enumerate(self.headers):
            self.grid.setColumnHidden(column, header in self.hidden)
        self._apply_highlight()  # подсветка могла попасть на скрытый столбец
        self.grid.update_handle()

    def editing_field(self) -> QLineEdit | None:
        """Поле правки ячейки, если она сейчас идёт (иначе None): в нём Ctrl+Z — отмена набора."""
        focus = QApplication.focusWidget()
        if self.grid.state() == QAbstractItemView.State.EditingState and isinstance(focus, QLineEdit):
            return focus
        return None

    def undo(self) -> None:
        """Отменить правку таблицы (кнопка «Отменить»); пока правится ячейка — отменить набор в её поле."""
        field = self.editing_field()
        if field is not None:
            field.undo()
            return
        self.page.undo()

    def redo(self) -> None:
        """Повторить отменённую правку (кнопка «Повторить»); пока правится ячейка — повторить набор."""
        field = self.editing_field()
        if field is not None:
            field.redo()
            return
        self.page.redo()

    def save(self) -> None:
        """Ctrl+S: сохранить таблицу (как «Сохранить в таблицу» на «Записях»); недописанная ячейка
        сначала записывается (фокус уходит из её поля)."""
        if self.grid.state() == QAbstractItemView.State.EditingState:
            self.grid.setFocus()
            QApplication.processEvents()
        self.page.save()

    def revert(self) -> None:
        """«Вернуть как в файлах»: забыть все несохранённые правки таблицы (с подтверждением)."""
        if self.page.table is None or not self.page.has_changes:
            return
        answer = QMessageBox.question(self, "Вернуть как в файлах",
                                      "Забыть все несохранённые правки таблицы? Отменить это будет нельзя.",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self.page.discard()

    # ------------------------------------------------------------------ подсветка связи с сайдбаром

    def highlight_column(self, header: str) -> None:
        """Подсветить столбец колонки header (щелчок в её поле в сайдбаре) и прокрутить к нему."""
        self.highlighted = header if header in self.headers else None
        if self.isHidden():
            return
        self._apply_highlight()
        if self.highlighted is not None and self.highlighted not in self.hidden:
            self._scroll_to_column(self.headers.index(self.highlighted))

    def _apply_highlight(self) -> None:
        """Заголовок и ячейки подсвеченного столбца (column делегата — −1, если колонки нет)."""
        column = self.headers.index(self.highlighted) if self.highlighted in self.headers else -1
        self.delegate.column = column
        self.grid.viewport().update()
        for c in range(self.grid.columnCount()):
            item = self.grid.horizontalHeaderItem(c)
            if item is None:
                continue
            font = item.font()
            font.setBold(c == column)
            item.setFont(font)
            item.setBackground(QBrush(HIGHLIGHT_HEADER_COLOR) if c == column else QBrush())

    def _scroll_to_column(self, column: int) -> None:
        """Прокрутить таблицу по горизонтали, чтобы столбец был виден (строки не двигаются)."""
        x = self.grid.columnViewportPosition(column)
        width = self.grid.columnWidth(column)
        view = self.grid.viewport().width()
        bar = self.grid.horizontalScrollBar()
        if x < 0:
            bar.setValue(bar.value() + x - 8)
        elif x + width > view:
            bar.setValue(bar.value() + x + width - view + 8)

    def _update_buttons(self) -> None:
        """Доступность кнопок, счётчик правок и заголовок окна."""
        table = self.page.table
        self.undo_button.setEnabled(table is not None and bool(table.undo_stack))
        self.redo_button.setEnabled(table is not None and bool(table.redo_stack))
        self.add_button.setEnabled(table is not None)
        n = len(table.changes) + len(table.new_columns) if table is not None else 0
        self.changes_label.setText(f"Несохранённых правок: {n} (в файл — Ctrl+S)" if n else "Всё сохранено")
        self.revert_button.setEnabled(n > 0)
        self.columns_button.setEnabled(table is not None and bool(self.headers))
        self.columns_button.setToolTip(
            "Скрыть или показать столбцы таблицы (данные в скрытых не меняются)"
            + (f"\nСкрыто столбцов: {len(self.hidden)}" if self.hidden else ""))
        name = table.path.name if table is not None else ""
        self.setWindowTitle(f"Таблица — {name}" + (" *" if n else ""))

    def closeEvent(self, event: Any) -> None:
        """Закрытие окна: снять подсветку поля в сайдбаре и столбца в таблице."""
        self.highlighted = None
        self.delegate.column = -1
        self.page.highlight_field(None)
        super().closeEvent(event)
