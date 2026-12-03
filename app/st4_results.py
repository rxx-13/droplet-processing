"""Области st4 в мм от c_y для просмотра и импорта результатов."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import numpy as np
from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QComboBox, QFormLayout, QWidget
from scipy.io import loadmat
from scipy.io.matlab import MatReadError

from lib.analysis.dataset import LABELS, DataTable, Source
from lib.common import files
from lib.common.jobs import load_module
from lib.common.records import Record, record_setting
from lib.common.table_edit import EditableTable, is_empty
from lib.st4.areas import Area, area_file_name, area_grid_mm, px_per_frame_to_m_per_s, px_to_mm, tracks_in_area

ST2_FILE = "ptv_unfiltered.mat"


@dataclass(frozen=True)
class AreaChoice:
    """Отступ нижней границы вверх от c_y и высота прямоугольника, оба в мм."""

    low: float
    height: float

    @property
    def filename(self) -> str:
        """Основа имени файлов st4, где размеры округлены до десятых."""
        return area_file_name(self.height, self.low)

    @property
    def label(self) -> str:
        """Краткое описание выбранных границ для сводки."""
        return f"нижняя граница {self.low:.8g} мм от c_y, высота {self.height:.8g} мм"


class AreaPicker(QWidget):
    """Сначала выбирается нижняя граница, затем доступная на ней высота."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.low = QComboBox()
        self.height = QComboBox()
        self.areas: dict[float, list[float]] = {}
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.addRow("Нижняя граница от c_y, мм", self.low)
        self.low.setToolTip("Положительное значение откладывается вверх от c_y каждой записи")
        form.addRow("Высота области, мм", self.height)
        self.low.currentIndexChanged.connect(self._low_changed)
        self.height.currentIndexChanged.connect(self.changed)
        self.set_areas(set())

    def choice(self) -> AreaChoice | None:
        """Текущая пара, если заполнены оба поля."""
        low, height = self.low.currentData(), self.height.currentData()
        return AreaChoice(low, height) if low is not None and height is not None else None

    @staticmethod
    def _fill(box: QComboBox, values: list[float], selected: float | None, prompt: str) -> None:
        """Показать числа по возрастанию и сохранить выбранное значение, если оно доступно."""
        with QSignalBlocker(box):
            box.clear()
            box.setPlaceholderText(prompt)
            for value in sorted(values):
                box.addItem(f"{value:.8g}", value)
            index = box.findData(selected)
            box.setCurrentIndex(0 if index < 0 and len(values) == 1 else index)
            box.setEnabled(bool(values))

    def set_areas(self, areas: set[AreaChoice], preferred: AreaChoice | None = None) -> None:
        """Обновить доступные пары; сохранить текущий или явно указанный выбор."""
        old = self.choice()
        low = preferred.low if preferred else self.low.currentData()
        height = preferred.height if preferred else self.height.currentData()
        self.areas = {}
        for area in areas:
            self.areas.setdefault(area.low, []).append(area.height)
        self._fill(self.low, list(self.areas), low, "Выберите нижнюю границу")
        self._fill(self.height, self.areas.get(self.low.currentData(), []), height, "Выберите высоту")
        if self.choice() != old:
            self.changed.emit()

    def _low_changed(self) -> None:
        """Показать высоты, рассчитанные для этой нижней границы."""
        self._fill(self.height, self.areas.get(self.low.currentData(), []),
                   self.height.currentData(), "Выберите высоту")
        self.changed.emit()


def read_summary(folder: Path) -> dict[AreaChoice, np.ndarray]:
    """Строки _all_stat.dat с траекториями, по ключу из первых двух колонок."""
    try:
        stat = files.load_dat(folder / "_all_stat.dat")
    except FileNotFoundError:
        return {}
    if stat.size and stat.shape[1] != 6:
        raise ValueError("ожидаются 6 столбцов в _all_stat.dat")
    return {AreaChoice(float(row[1]), float(row[0])): row
            for row in stat if np.isfinite(row[:2]).all() and row[2] > 0}


def read_tracks(folder: Path, choice: AreaChoice) -> np.ndarray:
    """Сохранённые траектории области. Проверка размеров учитывает округление имени файла."""
    path = folder / f"{choice.filename}.mat"
    if not path.is_file():
        tracks = files.load_dat(path.with_suffix(".dat"))
        if tracks.size and tracks.shape[1] == 5:
            return tracks
        raise ValueError(f"нет таблицы траекторий для области {choice.label}")
    mat = loadmat(path, variable_names=["p_in_area_scale", "area_hight_scale_mm", "area_low_edge_hight_scale_mm"])
    height = float(f"{mat['area_hight_scale_mm'].item():.7e}")
    low = float(f"{mat['area_low_edge_hight_scale_mm'].item():.7e}")
    if AreaChoice(low, height) != choice:
        raise ValueError(f"{path.name} содержит другую область")
    tracks = mat["p_in_area_scale"]
    if tracks.ndim != 2 or tracks.shape[1] < 5:
        raise ValueError(f"неверная таблица траекторий в {path.name}")
    return tracks[:, :5]


def saved_empty_area(folder: Path, filename: str) -> bool:
    """Проверить отметку нулевого результата для области из завершённого st4."""
    if not (folder / "_all_stat.dat").is_file():
        return False
    try:
        data = files.load_dat(folder / f"{filename}.dat")
    except (FileNotFoundError, ValueError):
        return False
    return data.shape == (1, 1) and data[0, 0] == 0


def configured_areas(settings: ModuleType) -> set[AreaChoice]:
    """Сетка областей из настроек в мм, если эксперимент использует этот формат."""
    grid = area_grid_mm(settings)
    if grid is None:
        return set()
    edges, heights = grid
    return {AreaChoice(float(f"{low:.7e}"), float(f"{height:.7e}"))
            for low in edges for height in heights}


def legacy_areas(settings: ModuleType, record: Record) -> set[AreaChoice]:
    """Перевести старую сетку в пикселях в области, доступные из st2 до запуска st4."""
    if record.cy is None:
        return set()
    try:
        scale = record_setting(record, settings, "SCALE_MM_PER_PX")
    except (AttributeError, ValueError, TypeError):
        return set()
    if not np.isfinite(scale) or scale <= 0:
        return set()
    return {AreaChoice(float(f"{(record.cy - edge) * scale:.7e}"), float(f"{height * scale:.7e}"))
            for edge in getattr(settings, "AREA_LOW_EDGES", ())
            for height in getattr(settings, "AREA_HEIGHTS", ())
            if np.isfinite(edge) and np.isfinite(height) and height > 0}


@dataclass
class AreaMeasurement:
    """Траектории выбранной области, значения для таблицы и данные для графика."""

    area: Area
    scale: float
    tracks: list[np.ndarray]
    means: np.ndarray
    inside: list[np.ndarray]
    data: np.ndarray


def measure_area(record: Record, settings: ModuleType, choice: AreaChoice, path: Path) -> AreaMeasurement:
    """Применить прямоугольник относительно c_y к готовым траекториям st2."""
    if record.cx is None or record.cy is None:
        raise ValueError("не задан центр затравки c_x, c_y")
    scale = record_setting(record, settings, "SCALE_MM_PER_PX")
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError("масштаб должен быть положительным числом")
    fps = record_setting(record, settings, "FPS")
    if not np.isfinite(fps) or fps <= 0:
        raise ValueError("FPS должен быть положительным числом")
    bottom = record.cy - choice.low / scale
    top = bottom - choice.height / scale
    area = Area(tuple(settings.AREA_X), (top, bottom))
    tracks = files.load_cell(path, "p_arr")
    means, inside = tracks_in_area(tracks, area)
    data = np.column_stack((px_to_mm(means[:, :2], scale, record.cx, record.cy),
                            px_per_frame_to_m_per_s(means[:, 2:4], scale, fps),
                            means[:, 4] * scale * 1000))
    return AreaMeasurement(area, scale, tracks, means, inside, data)


@dataclass
class AreaResult:
    """Данные области, источник и сообщение о переходе на st2 после ошибки чтения st4."""

    data: np.ndarray | None
    origin: str
    measurement: AreaMeasurement | None = None
    warning: str = ""
    stat: np.ndarray | None = None


def has_current_st4(folder: Path, st2_path: Path | None) -> bool:
    """Есть ли сводка st4, записанная после доступных траекторий st2."""
    try:
        modified = (folder / "_all_stat.dat").stat().st_mtime_ns
    except OSError:
        return False
    try:
        return st2_path is None or modified >= st2_path.stat().st_mtime_ns
    except FileNotFoundError:
        return True


def load_area(record: Record, settings: ModuleType, choice: AreaChoice, folder: Path,
              st2_path: Path | None, summary: dict[AreaChoice, np.ndarray],
              known: set[AreaChoice], details: bool = True) -> AreaResult | None:
    """Предпочитать готовый st4, если он читается и исходные траектории st2 не обновились."""
    from_st4 = has_current_st4(folder, st2_path)
    stat = summary.get(choice)
    same_name = {area for area in known | summary.keys() if area.filename == choice.filename}
    warning = ""
    if from_st4 and stat is not None:
        if not details:
            return AreaResult(None, "st4", stat=stat[2:])
        try:
            if len(same_name) > 1 and not (folder / f"{choice.filename}.mat").is_file():
                raise ValueError("имя DAT совпадает у нескольких областей")
            data = read_tracks(folder, choice)
            if len(data) != stat[2]:
                raise ValueError(f"число траекторий в области ({len(data)}) отличается от сводки ({stat[2]:g})")
            return AreaResult(data, "st4")
        except (OSError, TypeError, ValueError, KeyError, IndexError, MatReadError) as error:
            if st2_path is None:
                raise
            warning = str(error)
    if from_st4 and stat is None and same_name == {choice} and saved_empty_area(folder, choice.filename):
        return AreaResult(np.empty((0, 5)), "st4")
    if st2_path is None:
        return None
    measurement = measure_area(record, settings, choice, st2_path)
    return AreaResult(measurement.data, "st2", measurement, warning)


@dataclass
class ExperimentAreas:
    """Таблица и настройки эксперимента, сводки st4 и доступные траектории st2."""

    source: Source
    settings: ModuleType
    table: EditableTable
    records: list[tuple[int, Record, Path | None, dict[AreaChoice, np.ndarray]]]
    configured: set[AreaChoice]

    @classmethod
    def read(cls, source: Source, settings_path: Path, problems: list[str]) -> "ExperimentAreas":
        """Собрать список записей с результатами, пока не загружая траектории."""
        settings = load_module(settings_path, f"analysis_settings_{source.experiment}")
        try:
            configured = configured_areas(settings)
        except ValueError as error:
            problems.append(f"{source.label}: {error}")
            configured = set()
        table = EditableTable(source.table_file)
        records = []
        for row in range(len(table)):
            record = table.record(row)
            if record is None:
                continue
            folder = record.st4_dir(source.results_dir)
            try:
                summary = read_summary(folder)
            except (OSError, ValueError) as error:
                problems.append(f"{folder}: {error}")
                summary = {}
            st2_path = record.st2_dir(source.results_dir) / ST2_FILE
            has_tracks = st2_path.is_file()
            if summary or has_tracks:
                records.append((row, record, st2_path if has_tracks else None, summary))
        return cls(source, settings, table, records, configured)

    def choices(self) -> set[AreaChoice]:
        """Сетка из настроек в мм или пары из сохранённых сводок для старого формата."""
        if self.configured:
            return self.configured
        return {choice for _, record, path, summary in self.records
                for choice in (summary or (legacy_areas(self.settings, record) if path else ()))}

    def load(self, choice: AreaChoice, level: str, problems: list[str],
             progress: Callable[[], None] | None = None) -> DataTable:
        """Загрузить готовый st4 для выбранной области или взять её из st2 при отсутствии результата."""
        blocks = []
        numeric = [h for h in self.table.headers if self.table.is_numeric(h)]
        known = self.choices()
        used = set(LABELS) | {"area_source"}
        metadata = {}
        for header in numeric:
            column = header
            while column in used:
                column = f"table_{column}"
            used.add(column)
            metadata[header] = column
        for row, record, st2_path, summary in self.records:
            if progress is not None:
                progress()
            folder = record.st4_dir(self.source.results_dir)
            try:
                result = load_area(record, self.settings, choice, folder, st2_path, summary, known, level == "tracks")
            except Exception as error:  # недоступная калибровка или неполные результаты записи
                problems.append(f"{self.source.label}/{record.name}: {error}")
                continue
            if result is None:
                continue
            if result.warning:
                problems.append(f"{self.source.label}/{record.name}: {result.warning}; пересчитано из st2")
            tracks = result.data
            if tracks is not None and not len(tracks):
                continue
            if level == "tracks":
                values = dict(zip(("x", "y", "vx", "vy", "r"), tracks.T, strict=True))
            else:
                aggregate = result.stat if result.stat is not None else np.r_[len(tracks), tracks[:, 2:].mean(axis=0)]
                values = dict(zip(("tracks", "vx", "vy", "r"), aggregate.reshape(-1, 1), strict=True))
            n = len(values["r"])
            columns = {"experiment": np.full(n, self.source.experiment, dtype=object),
                       "source": np.full(n, self.source.origin, dtype=object),
                       "area_source": np.full(n, result.origin, dtype=object),
                       "record": np.full(n, record.name, dtype=object), **values,
                       "v": np.hypot(values["vx"], values["vy"]),
                       "area_height": np.full(n, choice.height), "area_low_edge": np.full(n, choice.low)}
            labels = {}
            for header, column in metadata.items():
                value = self.table.value(row, header)
                columns[column] = np.full(n, np.nan if is_empty(value) else float(value))
                labels[column] = self.table.descriptions.get(header, "")
            blocks.append(DataTable(columns, labels))
        return DataTable.concat(blocks)
