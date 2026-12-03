r"""Проверка физики на искусственной съёмке: капли известного радиуса летят с известной скоростью.

Рисуются кадры (светлый фон, тёмные круглые капли), таблица записей и настройки — во временной
папке. Затем по очереди выполняются st1, st2 и st4 (функции process_record из main/) и проверяется,
что найдены все капли, их радиусы и скорость, а средние в области st4 в мм, м/с и мкм совпадают
с заданными. Отдельно — что окно просмотра st1 (tools/st1_viewer.py) показывает все виды и что
приложение (app/) открывает записи, показывает все виды, открывает запись и без значения настройки-колонки
(с пояснением под кадром), задаёт SURFACE_ROW щелчком по кадру, заполняет и сохраняет таблицу и настройки,
запускает стадии в фоновых процессах (с тем же результатом, что скрипты main/) и показывает результаты.
От конкретного эксперимента и от MATLAB проверка не зависит.

Запуск:  .venv\Scripts\python.exe -B -m pytest tests\test_synthetic.py
"""

import importlib.util
import json
import os
import shutil
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace

import matplotlib
import numpy as np
import pytest
from openpyxl import Workbook, load_workbook
from PIL import Image

from lib.common import files
from lib.common.config_edit import SettingsFile
from lib.common.experiment_edit import create_experiment
from lib.common.records import read_records
from lib.common.table_edit import read_table

matplotlib.use("Agg")  # окно просмотра рисуется в память, на экран не выводится
ROOT = Path(__file__).resolve().parents[1]

WIDTH, HEIGHT = 640, 384
N_FRAMES = 14  # кадров в диапазоне записи; перед ними — кадр фона
VELOCITY = (2.5, -1.5)  # px/кадр (y вниз)
BACKGROUND, DROPLET = 200.0, 60.0  # яркость фона и капель
SCALE, FPS = 0.05, 4000.0  # мм/px, кадров/с
CX, CY = 0.0, 400.0  # начало координат st4, px

# капли: (x, y на первом кадре диапазона, радиус), px — три ряда по пять
DROPLETS = [(x, y, r)
            for y, radii in ((110, (4, 5, 6, 7, 8)), (200, (8, 7, 6, 5, 4)), (290, (5, 6, 7, 8, 6)))
            for x, r in zip((90, 200, 310, 420, 530), radii)]

THRESHOLDS = SimpleNamespace(
    RIM_GRAY_RANGE=(-110, 0), RIM_BINARIZE_THRESHOLD=0.15, RIM_CLOSE_RADIUS=5, RIM_DILATE_RADIUS=5,
    DROPLET_GRAY_RANGE=(0.05, 1.0), CANNY_THRESHOLD=0.1, DROPLET_OPEN_RADIUS=1, DROPLET_MIN_PIXELS=5,
    DROPLET_CLOSE_RADIUS=5,
    PIV_WINDOW=128, PIV_STEP=64, PIV_MAX_DISPLACEMENT=30, PIV_MIN_PEAK_RATIO=1.0,
    PIV_FILTER_MIN_PEAK_RATIO=1.2, PIV_FILTER_MIN_DISPLACEMENT=1.0, PIV_FILTER_MEDIAN_SIZE=3,
    PTV_SEARCH_RADIUS=20, PTV_MAX_RADIUS_RATIO=2.0, PTV_MAX_FRAME_GAP=3, PTV_MAX_DEVIATION=0.05,
    PTV_MIN_STRAIGHTNESS=0.995, PTV_PIV_WEIGHT=0.0, PTV_POLY_POINTS=16,
    TRACKS_PLOT_MIN_POINTS=5, AREA_PLOT_ARROW_SCALE=0.62, AREA_PLOT_Y_LIMITS_MM=(5, 60),
    PIV_PLOT_ARROW_SCALE=10, PIV_PLOT_SPEED_MAX=7,
)


def _frame(k: int | None) -> np.ndarray:
    """Кадр k (с 1) диапазона; None — фон без капель. Края капель сглажены (4×4 подвыборки)."""
    sub = 4
    yy, xx = np.mgrid[0 : HEIGHT * sub, 0 : WIDTH * sub]
    x = (xx + 0.5) / sub + 0.5  # координаты пикселей с 1, как в MATLAB
    y = (yy + 0.5) / sub + 0.5
    inside = np.zeros(x.shape, dtype=bool)
    if k is not None:
        for x0, y0, r in DROPLETS:
            cx, cy = x0 + VELOCITY[0] * (k - 1), y0 + VELOCITY[1] * (k - 1)
            inside |= (x - cx) ** 2 + (y - cy) ** 2 <= r**2
    coverage = inside.reshape(HEIGHT, sub, WIDTH, sub).mean(axis=(1, 3))
    return BACKGROUND + (DROPLET - BACKGROUND) * coverage


def _script(folder: str, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / folder / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def run(tmp_path_factory) -> SimpleNamespace:
    """Искусственная запись и результаты всех трёх стадий."""
    root = tmp_path_factory.mktemp("synthetic")
    images = root / "images" / "rec1"
    images.mkdir(parents=True)
    Image.fromarray(np.round(_frame(None)).astype(np.uint8)).save(images / "rec1_0001.png")
    for k in range(1, N_FRAMES + 1):
        Image.fromarray(np.round(_frame(k)).astype(np.uint8)).save(images / f"rec1_{k + 1:04d}.png")

    wb = Workbook()
    ws = wb.active
    ws.append(["cond_num", "rec_name", "images_path_side", "start_frame", "fin_frame", "rim", "cx", "cy"])
    ws.append(["описание"] * 8)
    ws.append([1, "rec1", "rec1", 2, N_FRAMES + 1, 5000, CX, CY])
    wb.save(root / "table.xlsx")

    settings = SimpleNamespace(
        IMAGES_DIR=str(root / "images"), TABLE_FILE=str(root / "table.xlsx"), OUTPUT_DIR=str(root / "out"),
        CONDITIONS=[], RECORDS=[], SCALE_MM_PER_PX=SCALE, FPS=FPS,
        SURFACE_ROW=HEIGHT + 1, BACKGROUND_FRAME=1, ERASE_REGIONS=[],  # воды в кадре нет; фон — первый файл
        AREA_X=(0, WIDTH), AREA_HEIGHTS=[60], AREA_LOW_EDGES=[150, 240, 330],
    )
    (record,) = read_records(Path(settings.TABLE_FILE))
    for stage in ("st1_droplets_separation", "st2_ptv", "st4_droplets_in_area"):
        _script("main", stage).process_record(record, settings, THRESHOLDS)
    out = Path(settings.OUTPUT_DIR)
    return SimpleNamespace(settings=settings, record=record, out=out,
                           st1=record.st1_dir(out), st2=record.st2_dir(out), st4=record.st4_dir(out))


def _true_centers(k: int) -> np.ndarray:
    return np.array([[x + VELOCITY[0] * (k - 1), y + VELOCITY[1] * (k - 1)] for x, y, _ in DROPLETS])


def test_st1_finds_every_droplet_with_its_position_and_radius(run):
    centers = files.load_cell(run.st1 / "particles.mat", "centers_arr")
    radii = files.load_cell(run.st1 / "particles.mat", "radii_arr")
    true_r = np.array([r for _, _, r in DROPLETS], dtype=float)
    for k in range(1, N_FRAMES + 1):
        found, truth = centers[k - 1].reshape(-1, 2), _true_centers(k)
        distance = np.hypot(*(found[:, None, :] - truth[None, :, :]).transpose(2, 0, 1))
        nearest = distance.argmin(axis=0)  # ближайшая найденная капля для каждой настоящей
        assert distance.min(axis=0).max() < 0.5, f"кадр {k}: капля найдена дальше 0.5 px от настоящей"
        assert len(found) == len(truth), f"кадр {k}: найдено {len(found)} капель вместо {len(truth)}"
        # Метод MATLAB завышает радиус на 0.2–0.6 px — вопрос к специалисту Q11 (QUESTIONS.md), отсюда допуск 0.7 px
        np.testing.assert_allclose(radii[k - 1].ravel()[nearest], true_r, atol=0.7, err_msg=f"кадр {k}")


def test_st1_piv_velocity_at_droplets(run):
    xd = files.load_cell(run.st1 / "particles.mat", "xd_q_arr")
    yd = files.load_cell(run.st1 / "particles.mat", "yd_q_arr")
    vx = np.concatenate([a.ravel() for a in xd])
    vy = np.concatenate([a.ravel() for a in yd])
    ok = ~np.isnan(vx)
    assert ok.mean() > 0.9, "скорость PIV не определена у многих капель"
    np.testing.assert_allclose(np.median(vx[ok]), VELOCITY[0], atol=0.1)
    np.testing.assert_allclose(np.median(vy[ok]), VELOCITY[1], atol=0.1)


def test_st2_one_long_track_per_droplet(run):
    tracks = files.load_cell(run.st2 / "ptv_unfiltered.mat", "p_arr")
    long_tracks = [t for t in tracks if t.shape[0] >= N_FRAMES - 3]
    assert len(long_tracks) == len(DROPLETS), f"длинных траекторий {len(long_tracks)} вместо {len(DROPLETS)}"
    for t in long_tracks:
        frames, x, y = t[:, 0], t[:, 3], t[:, 4]
        np.testing.assert_allclose(np.diff(x) / np.diff(frames), VELOCITY[0], atol=0.3)
        np.testing.assert_allclose(np.diff(y) / np.diff(frames), VELOCITY[1], atol=0.3)


def test_st4_means_in_physical_units(run):
    stat = files.load_dat(run.st4 / "_all_stat.dat")
    assert stat.shape[0] == 3, "в каждой из трёх областей должны быть траектории"
    vx_true = VELOCITY[0] * SCALE / 1000 * FPS  # м/с
    vy_true = -VELOCITY[1] * SCALE / 1000 * FPS  # м/с, ось y вверх
    np.testing.assert_allclose(stat[:, 3], vx_true, rtol=0.03)
    np.testing.assert_allclose(stat[:, 4], vy_true, rtol=0.03)
    for (low, n_tracks, r_mean) in zip(stat[:, 1], stat[:, 2], stat[:, 5]):
        assert n_tracks >= 5, f"область с нижним краем {low} мм: всего {n_tracks} траекторий"
        assert 4 * SCALE * 1000 * 0.9 < r_mean < 8 * SCALE * 1000 * 1.1  # мкм, в пределах размеров капель


def test_st4_takes_fps_from_a_table_column(run, tmp_path):
    """FPS = "fps" в settings.py: у записи своё значение из колонки таблицы (здесь 5000 вместо 4000)."""
    table = tmp_path / "table.xlsx"
    workbook = load_workbook(run.settings.TABLE_FILE)
    sheet = workbook.active
    sheet.cell(1, 9).value, sheet.cell(2, 9).value, sheet.cell(3, 9).value = "fps", "кадров в секунду", 5000
    workbook.save(table)

    out = tmp_path / "out"
    shutil.copytree(run.out / "PTV", out / "PTV")  # готовый результат st2 — st4 считает только его
    settings = SimpleNamespace(**{**vars(run.settings), "TABLE_FILE": str(table), "OUTPUT_DIR": str(out),
                                  "FPS": "fps"})
    (record,) = read_records(table)
    _script("main", "st4_droplets_in_area").process_record(record, settings, THRESHOLDS)

    stat = files.load_dat(record.st4_dir(out) / "_all_stat.dat")
    vx_true = VELOCITY[0] * SCALE / 1000 * 5000  # м/с
    np.testing.assert_allclose(stat[:, 3], vx_true, rtol=0.03)


def _viewer(run):
    return _script("tools", "st1_viewer").Viewer(run.settings, THRESHOLDS, workers=0)  # без фоновых процессов


def test_st1_viewer_shows_every_view_with_matching_caption(run):
    viewer = _viewer(run)
    assert "кадр 1 из" in viewer.ax.get_title() and "капель: Python 15" in viewer.ax.get_title()
    viewer.ax.set_xlim(100, 300)  # увеличение сохраняется при листании и смене вида
    for key in ("1", "2", "3", "4", "5", "m", "3"):
        viewer.press(key)
        assert "ошибка" not in viewer.ax.get_title(), f"клавиша {key}: {viewer.ax.get_title()}"
    viewer.press("right")
    viewer.release("right")
    assert viewer.k == 2 and "кадр 2 из" in viewer.ax.get_title()
    assert viewer.ax.get_xlim() == (100, 300)
    viewer.press("end")
    viewer.press("5")
    assert viewer.k == N_FRAMES and f"кадр {N_FRAMES} из" in viewer.ax.get_title()
    viewer.close()


def test_st1_viewer_slideshow_by_space_and_by_holding_arrow(run):
    viewer = _viewer(run)
    viewer.press(" ")  # пуск: кадр на каждый тик таймера
    for _ in range(5):
        viewer.tick()
    assert viewer.k == 6 and "кадр 6 из" in viewer.ax.get_title()
    viewer.press(" ")  # стоп
    viewer.tick()
    assert viewer.k == 6
    viewer.press("left")  # шаг назад сразу ...
    viewer.held_since -= 1  # ... стрелку держат уже секунду — слайдшоу назад
    viewer.tick()
    viewer.tick()
    assert viewer.k == 3
    viewer.release("left")
    viewer.tick()
    assert viewer.k == 3
    viewer.close()


def test_st1_viewer_computes_frames_exactly_like_st1(run):
    from lib.st1.preview import RecordPreview

    preview = RecordPreview(run.record, run.settings, THRESHOLDS)
    centers, radii, xd, yd = files.load_particles(run.st1)
    for k in (1, 7, N_FRAMES):  # последний кадр: скорость по PIV последней пары, как в st1
        result = preview.result(k)
        np.testing.assert_array_equal(result.centers, centers[k - 1])
        np.testing.assert_array_equal(result.radii, radii[k - 1])
        np.testing.assert_array_equal(result.xd, xd[k - 1])
        np.testing.assert_array_equal(result.yd, yd[k - 1])


def test_app_opens_records_shows_every_view_and_saves_the_table(run, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # окно без экрана
    from PySide6.QtWidgets import QApplication

    from app.records_page import VIEW_KEYS
    from app.window import MainWindow

    application = QApplication.instance() or QApplication([])  # noqa: F841 — нужно окну
    # копия таблицы с ещё одной, незаполненной записью rec2 (её кадры — копия кадров rec1)
    table = tmp_path / "table.xlsx"
    workbook = load_workbook(run.settings.TABLE_FILE)
    workbook.active.append([1, "rec2", "rec2"])
    workbook.save(table)
    for name in ("rec1", "rec2"):
        shutil.copytree(Path(run.settings.IMAGES_DIR) / "rec1", tmp_path / "images" / name)
    settings = SimpleNamespace(**{**vars(run.settings), "TABLE_FILE": str(table),
                                  "IMAGES_DIR": str(tmp_path / "images"), "OUTPUT_DIR": str(tmp_path / "out")})
    window = MainWindow(settings, THRESHOLDS, workers=0)  # кадры считаются сразу, без фоновых процессов
    page = window.records

    assert page.list.rowCount() == 2 and page.list.item(0, 1).text() == "✓"
    assert "кадр 2 из 15" in page.title.text()  # rec1 открыта на начале диапазона (файл 2)
    for view in VIEW_KEYS.values():
        page.set_view(view)
        assert "шибка" not in page.info.text(), f"{view}: {page.info.text()}"
    page.set_view("droplets")
    assert "капель: Python 15" in page.info.text()
    page.bag_box.setChecked(True)  # удалённый бэг — полупрозрачной подсветкой поверх вида «капли»
    assert page.view.erased.isVisible() and "удалённый бэг" in page.info.text()
    page.bag_box.setChecked(False)
    assert not page.view.erased.isVisible()
    page.toggle_slideshow()
    for _ in range(3):
        page._slideshow_step()  # шаг таймера слайдшоу
    page.toggle_slideshow()
    assert page.number == 5

    page.switch_record(1)  # rec2: нет диапазона, rim и центра
    assert page.i == 1 and "кадр 1 из 15" in page.title.text() and "нужен rim" in page.info.text()
    page.fields["rim"].hint.click()  # подсказка «← 5000» — rim предыдущей заполненной записи
    page.recompute()  # то же делает таймер после правки rim
    page.go(3)  # файл 1 — фон, капли — с файла 2
    assert "капель: Python 15" in page.info.text()
    page.start_button.click()
    page.go(12)
    page.fin_button.click()
    page.center_button.click()
    page.view.clicked.emit(100.4, 200.6)  # щелчок по кадру в режиме «центр затравки»
    assert not page.center_button.isChecked() and window.windowTitle().endswith("*")

    page.bag_button.click()  # «Размер бэга»: Esc после первой точки — разметка отменяется
    page.view.clicked.emit(100.0, 50.0)
    page._cancel_marking()
    assert not page.bag_points and page.table.column("bag_length") is None
    page.bag_button.click()  # четыре точки: вторая — на вертикали первой, четвёртая — на горизонтали третьей
    for x, y in ((100.0, 50.0), (130.7, 90.0), (90.0, 200.0), (150.0, 210.3)):
        page.view.clicked.emit(x, y)
    assert not page.bag_button.isChecked() and "бэг: высота 2 мм, длина 3 мм (кадр 12)" in page.info.text()

    assert window.save() and not page.has_changes
    rec1, rec2 = read_records(table)
    assert (rec2.start_frame, rec2.fin_frame, rec2.rim, rec2.cx, rec2.cy) == (3, 12, 5000, 100, 201)
    assert rec1 == read_records(Path(run.settings.TABLE_FILE))[0]  # rec1 не тронута
    assert list((tmp_path / "out" / "table_backups").glob("table *.xlsx"))  # копия таблицы до записи
    sheet = load_workbook(table).active  # колонки бэга добавлены: 40 px и 60 px × 0.05 мм/px, кадр 12
    headers = [c.value for c in sheet[1]]
    assert headers[-3:] == ["bag_hight", "bag_length", "bag_frame"] and sheet.cell(2, len(headers)).value
    assert [sheet.cell(4, len(headers) - k).value for k in (2, 1, 0)] == [2, 3, 12]
    window.close()


def test_saving_reselects_the_record_and_applies_a_deferred_table_path(run, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from app.window import MainWindow

    application = QApplication.instance() or QApplication([])
    table = tmp_path / "table.xlsx"
    new_table = tmp_path / "other.xlsx"
    workbook = load_workbook(run.settings.TABLE_FILE)
    for name in ("rec2", "rec3"):
        workbook.active.append([1, name, name, 1, 1, 5000, 0, 400])
    workbook.save(table)
    workbook.active.delete_rows(3, 2)
    workbook.save(new_table)

    images = tmp_path / "images"
    for name in ("rec1", "rec2", "rec3"):
        directory = images / name
        directory.mkdir(parents=True)
        shutil.copyfile(Path(run.settings.IMAGES_DIR) / "rec1" / "rec1_0001.png", directory / "frame1.png")
    settings = _module_file(tmp_path / "settings.py", {**vars(run.settings), "TABLE_FILE": str(table),
                                                     "IMAGES_DIR": str(images), "OUTPUT_DIR": str(tmp_path / "out")})
    thresholds = _module_file(tmp_path / "thresholds.py", vars(THRESHOLDS))
    window = MainWindow(settings, thresholds, workers=0)
    page = window.records
    page.open_record(1, 1)
    page.set_value(page.table.column("rec_name"), None, [0])
    assert window.save()
    assert page.i == 0 and page.table.name(page.i) == page.frames.paths[0].parent.name == "rec2"

    page.set_value(page.table.column("rim"), 4200, [0])
    page.params.set_text("settings", "TABLE_FILE", repr(str(new_table)))
    page.apply_parameters()
    assert page.table.path == Path(page.settings.TABLE_FILE) == table
    assert window.save()
    application.processEvents()
    assert page.table.path == Path(page.settings.TABLE_FILE) == new_table and page.table.name(page.i) == "rec3"
    assert load_workbook(table).active["F4"].value == 4200
    window.close()


def test_app_opens_record_with_missing_table_values_and_shows_the_reason(run, tmp_path):
    """Настройка задана колонкой таблицы (surface_row, fps), а в строке записи пусто: запись всё равно
    открывается на виде 1, причина видна в окне, расчёт видов 2–5 отключается — и не остаётся кадр
    прошлой записи (раньше ValueError прерывал открытие до рисования)."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # окно без экрана
    from PySide6.QtWidgets import QApplication

    from app.window import MainWindow

    application = QApplication.instance() or QApplication([])  # noqa: F841 — нужно окну
    table = tmp_path / "table.xlsx"
    workbook = load_workbook(run.settings.TABLE_FILE)
    sheet = workbook.active
    sheet.cell(1, 9).value, sheet.cell(2, 9).value = "surface_row", "строка воды"
    sheet.cell(1, 10).value, sheet.cell(2, 10).value = "fps", "кадров в секунду"
    sheet.cell(3, 9).value, sheet.cell(3, 10).value = HEIGHT + 1, FPS  # у rec1 оба значения есть
    sheet.append([1, "rec2", "rec2", 2, N_FRAMES + 1, 5000, CX, CY, None, FPS])  # нет surface_row
    sheet.append([1, "rec3", "rec3", 2, N_FRAMES + 1, 5000, CX, CY, HEIGHT + 1])  # нет fps
    workbook.save(table)
    for name in ("rec1", "rec2", "rec3"):
        shutil.copytree(Path(run.settings.IMAGES_DIR) / "rec1", tmp_path / "images" / name)
    settings = SimpleNamespace(**{**vars(run.settings), "TABLE_FILE": str(table),
                                  "IMAGES_DIR": str(tmp_path / "images"), "OUTPUT_DIR": str(tmp_path / "out"),
                                  "SURFACE_ROW": "surface_row", "FPS": "fps"})
    window = MainWindow(settings, THRESHOLDS, workers=0)
    page = window.records
    page.set_view("droplets")
    assert "капель: Python 15" in page.info.text()  # rec1: оба значения из таблицы — расчёт идёт

    page.switch_record(1)  # rec2: в колонке surface_row пусто
    assert page.i == 1 and "rec2" in page.title.text()  # запись открылась, кадр — её, а не прежней
    assert not page.can_compute and "surface_row" in page.compute_error
    assert "surface_row" in page.info.text() and "#c00000" in page.info.styleSheet()
    assert {"surface_row", "fps"} <= page._setting_columns()  # заполнение поля пересчитает кадр
    page.set_view("frame")  # вид 1 показывается с пояснением, почему расчёт недоступен
    assert "surface_row" in page.info.text() and page.view.image.isVisible()

    page.switch_record(1)  # rec3: surface_row есть, fps пусто — считать можно
    assert page.i == 2 and page.can_compute and not page.compute_error
    page.set_view("droplets")
    assert "капель: Python 15" in page.info.text()
    page.set_view("piv_matlab")  # без fps скорость не посчитать — кадр как есть и причина
    assert "fps" in page.info.text() and page.view.image.isVisible()
    window.close()


def test_app_sets_surface_row_by_clicking_the_frame(run, tmp_path):
    """Кнопка «по кадру» у SURFACE_ROW: щелчок по кадру задаёт строку воды — в settings.py, если
    SURFACE_ROW число, или в колонку таблицы (только текущей записи); Ctrl+Z отменяет."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # окно без экрана
    from PySide6.QtWidgets import QApplication

    from app.window import MainWindow

    application = QApplication.instance() or QApplication([])  # noqa: F841 — нужно окну
    table = tmp_path / "table.xlsx"
    workbook = load_workbook(run.settings.TABLE_FILE)
    workbook.active.append([1, "rec2", "rec2", 2, N_FRAMES + 1, 5000, CX, CY])
    workbook.save(table)
    for name in ("rec1", "rec2"):
        shutil.copytree(Path(run.settings.IMAGES_DIR) / "rec1", tmp_path / "images" / name)
    settings = _module_file(tmp_path / "settings.py", {**vars(run.settings), "TABLE_FILE": str(table),
                                                       "IMAGES_DIR": str(tmp_path / "images"),
                                                       "OUTPUT_DIR": str(tmp_path / "out"),
                                                       "SURFACE_ROW": HEIGHT + 1})
    thresholds = _module_file(tmp_path / "thresholds.py", vars(THRESHOLDS))
    window = MainWindow(settings, thresholds, workers=0)
    page = window.records
    messages = []
    page.message.connect(messages.append)
    field = page.params.fields[("settings", "SURFACE_ROW")]
    assert field.pick_button is not None

    field.pick_button.click()  # SURFACE_ROW — число: значение пойдёт в настройки
    assert page.pick_mode
    page.view.clicked.emit(100.0, 123.6)
    assert not page.pick_mode and page.view.surface_line.isVisible()
    assert page.params.files["settings"].value("SURFACE_ROW") == 124 and page.params.has_changes
    assert any("SURFACE_ROW = 124" in text for text in messages)
    assert page.undo() and page.params.files["settings"].value("SURFACE_ROW") == HEIGHT + 1

    page.params.set_text("settings", "SURFACE_ROW", "surface_row")  # значение — из колонки таблицы
    page.apply_parameters()
    assert "surface_row" not in page.table.headers  # колонки ещё нет — её добавит щелчок
    field.pick_button.click()
    page.view.clicked.emit(100.0, 200.4)
    assert "surface_row" in page.table.headers and page.table.value(0, "surface_row") == 200
    assert "surface_row" in page.table.new_columns
    assert any("surface_row = 200" in text for text in messages)
    page.recompute()
    assert page.can_compute and not page.compute_error
    assert page.undo() and "surface_row" not in page.table.headers  # колонка и значение — один шаг

    field.pick_button.click()  # значение — только текущей записи, не всем выделенным
    page.view.clicked.emit(100.0, 200.4)
    page.selected = [0, 1]
    field.pick_button.click()
    page.view.clicked.emit(100.0, 220.4)
    assert page.table.value(0, "surface_row") == 220 and page.table.value(1, "surface_row") is None
    page.discard()  # несохранённые правки — иначе закрытие спросит, сохранять ли
    page.params.discard()
    window.close()


def test_app_table_editor_edits_adds_columns_fills_and_undoes(run, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # окно без экрана
    from PySide6.QtWidgets import QApplication, QTableWidgetSelectionRange

    from app.table_editor import ColumnsDialog
    from app.window import MainWindow

    application = QApplication.instance() or QApplication([])  # noqa: F841 — нужно окну
    table = tmp_path / "table.xlsx"
    workbook = load_workbook(run.settings.TABLE_FILE)
    for name in ("rec2", "rec3"):  # ещё две записи, чтобы было что растягивать
        workbook.active.append([1, name, name, 2, N_FRAMES + 1, 5000, CX, CY])
    workbook.save(table)
    for name in ("rec1", "rec2", "rec3"):
        shutil.copytree(Path(run.settings.IMAGES_DIR) / "rec1", tmp_path / "images" / name)
    settings = SimpleNamespace(**{**vars(run.settings), "TABLE_FILE": str(table),
                                  "IMAGES_DIR": str(tmp_path / "images"), "OUTPUT_DIR": str(tmp_path / "out")})
    window = MainWindow(settings, THRESHOLDS, workers=0)
    window.show()  # окно и диалог — видимые (без экрана)
    page = window.records
    page.open_table_editor()
    editor = page.table_editor
    assert editor.isVisible() and editor.grid.rowCount() == 3 and "rim" in editor.headers
    assert not editor.undo_button.isEnabled()

    column = editor.headers.index("rim")
    editor.grid.item(1, column).setText("321")  # как будто ввели в ячейку
    assert page.table.value(1, "rim") == 321 and page.table.changed(1, "rim")
    assert editor.undo_button.isEnabled()
    page.undo()
    assert page.table.value(1, "rim") == 5000  # вернулось значение из файла
    page.redo()
    assert page.table.value(1, "rim") == 321

    editor.grid.item(0, column).setText("111")
    editor.grid.setRangeSelected(QTableWidgetSelectionRange(0, column, 1, column), True)
    editor.fill_down()  # Ctrl+D: значение верхней строки — на все строки выделения
    assert [page.table.value(i, "rim") for i in (0, 1)] == [111, 111]
    page.undo()
    assert [page.table.value(i, "rim") for i in (0, 1)] == [111, 321]

    editor.grid.clearSelection()
    editor.grid.setCurrentCell(1, column)
    editor.grid.setRangeSelected(QTableWidgetSelectionRange(1, column, 1, column), True)
    editor.fill_down()  # одна ячейка — растянуть до конца таблицы
    assert [page.table.value(i, "rim") for i in range(3)] == [111, 321, 321]
    page.undo()

    assert page.add_column("ustar", "скорость, м/с")  # новая колонка видна и здесь, и в сайдбаре
    assert "ustar" in editor.headers and "ustar" in page.fields
    ustar = editor.headers.index("ustar")
    editor.grid.item(0, ustar).setText("0,25")  # запятая — тоже десятичный знак
    assert page.table.value(0, "ustar") == 0.25

    editor.grid.clearSelection()  # во всём выделении одно значение — оно на всё выделение
    editor.grid.setRangeSelected(QTableWidgetSelectionRange(0, ustar, 2, ustar), True)
    editor.fill_down()
    assert [page.table.value(i, "ustar") for i in range(3)] == [0.25, 0.25, 0.25]

    editor.grid.clearSelection()  # растянуть вправо: левое значение — на столбцы правее
    editor.grid.setRangeSelected(QTableWidgetSelectionRange(1, editor.headers.index("start_frame"),
                                                            1, editor.headers.index("fin_frame")), True)
    editor.fill_right()
    assert page.table.value(1, "fin_frame") == 2

    page._field_focused("start_frame")  # поле в сайдбаре подсвечивает свой столбец
    assert editor.delegate.column == editor.headers.index("start_frame")
    editor.grid.setCurrentCell(2, editor.headers.index("cx"))  # ячейка подсвечивает поле сайдбара
    assert page.highlighted_field == "cx" and page.fields["cx"].highlighted

    editor.hide_columns({"cond_num"})  # скрыть столбец; перестройка окна это не сбрасывает
    assert editor.grid.isColumnHidden(editor.headers.index("cond_num"))
    editor.refresh()
    assert editor.grid.isColumnHidden(editor.headers.index("cond_num"))
    editor.show_all_columns()
    assert not editor.grid.isColumnHidden(editor.headers.index("cond_num"))
    assert ColumnsDialog(editor.headers, {"cond_num"}, editor).hidden_columns() == {"cond_num"}

    assert window.save() and not page.has_changes
    sheet = load_workbook(table).active
    headers = [c.value for c in sheet[1]]
    assert headers.index("ustar") == len(headers) - 1 and sheet.cell(3, len(headers)).value == 0.25
    assert sheet.cell(3, headers.index("rim") + 1).value == 111
    assert not page.table.dirty  # после сохранения отменять и нечего, и нечего записывать
    window.close()


def _module_file(path: Path, values: dict) -> ModuleType:
    """Файл настроек (ИМЯ = значение  # комментарий) и модуль из него — как settings.py, thresholds.py."""
    path.write_text("".join(f"{name} = {value!r}  # {name.lower()}\n" for name, value in values.items()),
                    encoding="utf-8")
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_app_settings_panel_recomputes_frame_and_saves_files(run, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # окно без экрана
    from PySide6.QtWidgets import QApplication

    from app.window import MainWindow

    application = QApplication.instance() or QApplication([])  # noqa: F841 — нужно окну
    table = tmp_path / "table.xlsx"
    workbook = load_workbook(run.settings.TABLE_FILE)
    sheet = workbook.active
    sheet.cell(1, 9).value, sheet.cell(2, 9).value, sheet.cell(3, 9).value = "fps", "кадров в секунду", 5000
    workbook.save(table)
    settings = _module_file(tmp_path / "settings.py", {**vars(run.settings), "TABLE_FILE": str(table),
                                                       "OUTPUT_DIR": str(tmp_path / "out")})
    thresholds = _module_file(tmp_path / "thresholds.py", vars(THRESHOLDS))
    window = MainWindow(settings, thresholds, workers=0)
    page, panel = window.records, window.records.params
    page.go(3)
    page.set_view("droplets")
    assert "капель: Python 15" in page.info.text()

    panel.set_text("settings", "FPS", "fps")  # число заменяется именем колонки таблицы
    page.apply_parameters()
    assert panel.files["settings"].value("FPS") == "fps" and "капель: Python 15" in page.info.text()

    panel.set_text("thresholds", "RIM_GRAY_RANGE", "(-300, -200)")  # всё светлее границы — капель нет
    page.apply_parameters()  # то же делает таймер после правки
    assert "капель: Python 0" in page.info.text() and window.windowTitle().endswith("*")
    field = panel.fields[("thresholds", "RIM_BINARIZE_THRESHOLD")]
    field.sliders[0].setValue(800)  # ползунок 0…0.3 (вдвое больше значения 0.15)
    assert panel.files["thresholds"].edits["RIM_BINARIZE_THRESHOLD"] == field.edit.text() == "0.24"
    panel.set_text("thresholds", "RIM_CLOSE_RADIUS", "(1, 2)")  # не число — красным, правки нет
    assert "ffc9c9" in panel.fields[("thresholds", "RIM_CLOSE_RADIUS")].edit.styleSheet()
    assert "RIM_CLOSE_RADIUS" not in panel.files["thresholds"].edits
    panel.set_text("thresholds", "RIM_BINARIZE_THRESHOLD", "0.15")  # как в файле — правка снимается
    assert "RIM_BINARIZE_THRESHOLD" not in panel.files["thresholds"].edits

    assert window.save() and not panel.has_changes and not window.windowTitle().endswith("*")
    text = (tmp_path / "thresholds.py").read_text(encoding="utf-8")
    assert "RIM_GRAY_RANGE = (-300, -200)  # rim_gray_range\n" in text and "RIM_BINARIZE_THRESHOLD = 0.15  #" in text
    assert thresholds.RIM_GRAY_RANGE == (-300, -200)  # модуль в памяти — как файл
    assert 'FPS = "fps"' in (tmp_path / "settings.py").read_text(encoding="utf-8") and settings.FPS == "fps"

    # общая отмена приложения: правки таблицы и настроек — в одном порядке, где бы ни был курсор
    page.set_value("start_frame", 5, rows=[0])
    panel.set_text("thresholds", "RIM_GRAY_RANGE", "(-120, 0)")
    assert page.undo()  # последняя правка — настройка
    assert panel.files["thresholds"].text("RIM_GRAY_RANGE") == "(-300, -200)"
    assert page.undo()  # теперь правка таблицы
    assert page.table.value(0, "start_frame") == 2
    assert page.redo() and page.redo()
    assert page.table.value(0, "start_frame") == 5
    assert panel.files["thresholds"].text("RIM_GRAY_RANGE") == "(-120, 0)"
    page.discard()
    panel.discard()

    panel.set_text("thresholds", "RIM_GRAY_RANGE", "(-110, 0)")
    panel.discard()  # «Вернуть как в файлах»
    page.apply_parameters()
    assert not panel.has_changes and "капель: Python 0" in page.info.text()
    window.close()


def test_settings_panel_orders_sections_and_explains_fields(tmp_path):
    """Разделы — по порядку общие → st1 → st2 → st4 → графики, у полей — практические пояснения."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # окно без экрана
    from PySide6.QtWidgets import QApplication

    from app.params_page import ParamsPanel

    application = QApplication.instance() or QApplication([])  # noqa: F841 — нужно окну
    settings_path = tmp_path / "settings.py"
    settings_path.write_bytes((
        "# ---------- файлы\n"
        'IMAGES_DIR = "C:/images"  # кадры\n'
        "SCALE_MM_PER_PX = 0.05  # масштаб\n"
        "# ---------- st4: области поиска\n"
        "AREA_X = (0, 100)  # границы\n").encode("utf-8"))
    thresholds_path = tmp_path / "thresholds.py"
    thresholds_path.write_bytes((
        "# ---------- st1: удаление рима и крупных брызг\n"
        "RIM_DILATE_RADIUS = 5  # px\n"
        "# ---------- st1: поиск капель\n"
        "CANNY_THRESHOLD = 0.1  # px\n"
        "# ---------- st2: PTV-трекинг\n"
        "PTV_SEARCH_RADIUS = 20  # px\n"
        "# ---------- графики\n"
        "PIV_PLOT_SPEED_MAX = 7  # px\n").encode("utf-8"))
    modules = []
    for path in (settings_path, thresholds_path):
        spec = importlib.util.spec_from_file_location(path.stem, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        modules.append(module)
    panel = ParamsPanel()
    panel.load(*modules)
    assert [header.text() for header, _ in panel.headers] == [
        "файлы", "st1: удаление рима и крупных брызг", "st1: поиск капель", "st2: PTV-трекинг",
        "st4: области поиска", "графики"]
    field = panel.fields[("thresholds", "RIM_DILATE_RADIUS")]
    assert field.hint is not None and "Больше" in field.hint.text()
    assert panel.fields[("settings", "IMAGES_DIR")].hint is not None
    assert field.matches("фиолетовая кайма")  # пояснение участвует в поиске
    assert panel.fields[("settings", "SCALE_MM_PER_PX")].scale_button is not None  # «по фото…»
    panel.close()


def test_scale_dialog_measures_segment_on_a_photo(tmp_path):
    """Фото, две точки и длина в см/мм дают SCALE_MM_PER_PX (мм на пиксель)."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # окно без экрана
    from PySide6.QtWidgets import QApplication, QDialog

    from app.scale_dialog import ScaleDialog, mm_per_px

    application = QApplication.instance() or QApplication([])  # noqa: F841 — нужно окну
    photo = tmp_path / "ruler.png"
    Image.fromarray(np.full((80, 120), 200, dtype=np.uint8)).save(photo)
    assert mm_per_px(100, 1, "см") == pytest.approx(0.1)  # 1 см = 10 мм на 100 px
    assert mm_per_px(100, 10, "мм") == pytest.approx(0.1)
    dialog = ScaleDialog(photo)
    dialog.pick_point(10, 10)
    dialog.pick_point(110, 30)  # ближе горизонтальная прямая y = 10
    assert dialog.points == [(10, 10), (110, 10)] and dialog.pixel_length == pytest.approx(100)
    dialog.reset()
    dialog.pick_point(10, 10)
    dialog.pick_point(30, 100)  # ближе вертикальная прямая x = 10
    assert dialog.points == [(10, 10), (10, 100)] and dialog.pixel_length == pytest.approx(90)
    dialog.reset()
    dialog.pick_point(10, 10)
    dialog.pick_point(110, 30, snap=False)  # Shift — свободно, вдоль наклонной линейки
    assert dialog.points == [(10, 10), (110, 30)]
    assert dialog.pixel_length == pytest.approx(float(np.hypot(100, 20)))
    dialog.reset()
    dialog.pick_point(10, 10)
    dialog.pick_point(110, 10)
    assert dialog.pixel_length == pytest.approx(100)
    dialog.length_edit.setText("1")  # 1 см
    assert dialog.accept_scale() and dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.scale == pytest.approx(0.1)
    dialog.close()


def test_app_runs_stages_like_main_scripts_and_shows_results(run, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # окно без экрана
    from PySide6.QtWidgets import QApplication

    from app.st4_results import AreaChoice
    from app.window import MainWindow

    application = QApplication.instance() or QApplication([])
    settings = _module_file(tmp_path / "settings.py", {**vars(run.settings), "OUTPUT_DIR": str(tmp_path / "out"),
                                                     "AREA_HEIGHTS_MM": [3.0],
                                                     "AREA_LOW_EDGES_MM": [12.5, 8.0, 3.5]})
    thresholds = _module_file(tmp_path / "thresholds.py", vars(THRESHOLDS))
    window = MainWindow(settings, thresholds, workers=0)
    jobs, results = window.jobs, window.results

    def wait_for_jobs(seconds: float = 300) -> None:
        start = time.monotonic()
        while jobs.running and time.monotonic() - start < seconds:
            application.processEvents()  # таймер вкладки забирает сообщения процессов
            time.sleep(0.05)

    window.tabs.setCurrentWidget(jobs)
    jobs.set_checked([0])
    jobs.start()  # st1 → st2 → st4 в отдельном процессе
    wait_for_jobs()
    assert jobs.list.item(0, 5).text() == "st4 ✓" and jobs.progress.text() == "готово 1 из 1"
    assert "кадр 14 из 14" in jobs.log.toPlainText()  # ход работы st1 дошёл до окна

    out = Path(settings.OUTPUT_DIR)  # результаты — те же, что у скриптов main/ (фикстура run)
    for name in ("centers_arr", "radii_arr", "xd_q_arr"):
        ours, theirs = (files.load_cell(folder / "particles.mat", name) for folder in (run.record.st1_dir(out), run.st1))
        assert all(np.array_equal(a, b, equal_nan=True) for a, b in zip(ours, theirs))
    assert (run.record.st4_dir(out) / "_all_stat.dat").read_bytes() == (run.st4 / "_all_stat.dat").read_bytes()
    assert window.records.list.item(0, 4).text() == "✓"  # отметка «есть st4» на «Записях»
    binding = files.particle_frames(run.record.st1_dir(out) / "particles.mat")
    assert binding and binding[:2] == (2, N_FRAMES + 1) and len(binding[2]) == N_FRAMES

    window.tabs.setCurrentWidget(results)
    assert results.tracks_info.text().startswith("траекторий")
    results.tabs.setCurrentIndex(1)
    assert results.area_records.rowCount() == 1 and results.area_picker.choice() is None
    choice = AreaChoice(8.0, 3.0)
    results.area_picker.low.setCurrentIndex(results.area_picker.low.findData(choice.low))
    assert results.area_picker.choice() == choice and results.area_table.rowCount() >= 5
    assert "сохранённый st4" in results.area_info.text()
    results.refresh()
    assert results.area_picker.choice() == choice and results.area_table.rowCount() >= 5

    folder = run.record.st4_dir(out)
    for extension in ("mat", "dat"):
        (folder / f"{choice.filename}.{extension}").unlink()
    results.refresh()
    assert "пересчитано из st2" in results.area_info.text()
    assert len(results.area_figure.axes) == 2 and results.area_table.rowCount() >= 5

    jobs.start()
    jobs.stop()  # «Остановить» сразу после запуска
    assert jobs.progress.text() == "готово 0 из 1, остановлено 1" and not jobs.running
    window.close()


def test_job_runner_reports_error_and_stops_the_chain(run, tmp_path):
    from dataclasses import replace

    from lib.common.jobs import Job, JobRunner

    settings = _module_file(tmp_path / "settings.py", {**vars(run.settings), "OUTPUT_DIR": str(tmp_path / "out")})
    _module_file(tmp_path / "thresholds.py", vars(THRESHOLDS))
    missing = replace(run.record, path="нет такой записи")
    runner = JobRunner(2)
    runner.submit([Job(1, missing, ("st1", "st2"), settings.__file__, str(tmp_path / "thresholds.py"))])
    messages, start = [], time.monotonic()
    while (runner.busy() or not messages) and time.monotonic() - start < 120:
        messages += runner.poll()
        time.sleep(0.05)
    kinds = [(kind, stage) for _, kind, stage, _ in messages if kind != "log"]
    assert kinds == [("start", "st1"), ("error", "st1")]  # st2 после ошибки st1 не запускается
    assert "Нет папки с кадрами" in messages[-1][3]


def test_app_shows_saved_st1_results_without_recomputing(run):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # окно без экрана
    from PySide6.QtWidgets import QApplication

    from app.window import MainWindow

    application = QApplication.instance() or QApplication([])  # noqa: F841 — нужно окну
    window = MainWindow(run.settings, THRESHOLDS, workers=0)  # в OUTPUT_DIR — результаты st1 фикстуры
    page = window.records
    page.source_box.setCurrentIndex(page.source_box.findData("file"))  # «взять из результатов st1»
    page.set_view("droplets")
    page.go(3)
    assert page.info.text().startswith("из результатов st1") and "капель: Python 15" in page.info.text()
    page.bag_box.setChecked(True)  # маски удалённого в результатах st1 нет — подпись об этом
    assert not page.view.erased.isVisible() and "маски удалённого нет" in page.info.text()
    page.bag_box.setChecked(False)
    page.set_view("piv")
    assert "PIV файлов 3→4" in page.info.text()
    page.set_view("piv_matlab")
    assert page.info.text().startswith("из результатов st1")
    assert not page.computer.results  # ничего не пересчитывалось
    page.go(1)  # файл 1 — фон, вне диапазона записи
    assert "вне диапазона" in page.info.text()

    page.set_value(page.table.column("start_frame"), 1, [0])
    page.set_value(page.table.column("fin_frame"), N_FRAMES, [0])
    page.go(3)
    assert "другого диапазона кадров" in page.info.text()
    page.discard()

    page.source_box.setCurrentIndex(page.source_box.findData("compute"))  # «считать с текущими настройками»
    page.set_view("droplets")
    page.go(3)
    assert page.info.text().startswith("капель: Python 15") and page.computer.results
    window.close()


def test_results_processing_loads_st4_selects_plots_and_exports(run, tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # окно без экрана
    from PySide6.QtWidgets import QApplication

    from app.analysis_page import AnalysisPage
    from app.st4_results import AreaChoice
    from lib.analysis.dataset import Source, load

    application = QApplication.instance() or QApplication([])  # noqa: F841 — нужно окну
    source = Source("synth", "Python", Path(run.settings.TABLE_FILE), run.out)
    tracks, problems = load([source], "tracks")
    dats = [files.load_dat(p) for p in run.st4.glob("visota*.dat")]
    assert not problems and len(tracks) == sum(d.shape[0] for d in dats if d.shape[1] == 5)
    assert set(tracks.columns["record"]) == {"rec1"} and np.all(tracks.columns["cond_num"] == 1)
    v_true = np.hypot(VELOCITY[0], VELOCITY[1]) * SCALE / 1000 * FPS
    assert np.allclose(np.median(tracks.columns["v"]), v_true, rtol=0.05)  # |v| в м/с
    areas, _ = load([source], "areas")
    assert len(areas) == 3 and np.all(areas.columns["tracks"] >= 5)

    experiment = tmp_path / "experiments" / "synth"  # эксперимент в отдельной папке, как experiments/<имя>
    experiment.mkdir(parents=True)
    _module_file(experiment / "settings.py", vars(run.settings))
    page = AnalysisPage(tmp_path / "experiments")
    page.set_checked(["synth"])
    assert page.area_picker.choice() is None
    choice = AreaChoice(low=8.0, height=3.0)
    page.set_checked(["synth"], preferred=choice)
    page.load_data()
    area_mask = (tracks.columns["area_low_edge"] == choice.low) & (tracks.columns["area_height"] == choice.height)
    selected_tracks = tracks.take(area_mask)
    assert len(page.data) == len(selected_tracks) < len(tracks) and "Загружено строк" in page.data_info.text()
    assert set(page.data.columns["area_source"]) == {"st4"}
    assert np.allclose(page.data.columns["vx"], selected_tracks.columns["vx"])
    page.kind.setCurrentIndex(page.kind.findData("binned"))  # |v| по окнам r
    page.replot()
    assert page.series and np.nansum(page.series[0].count) == len(selected_tracks)
    row = page.add_condition()  # исключить самые мелкие капли выбранной области
    row.column.setCurrentIndex(row.column.findText("r"))
    row.mode.setCurrentIndex(1)
    row.low.setText(str(float(page.data.unique("r")[1])))
    page.color_by.setCurrentIndex(page.color_by.findData("record"))
    page.replot()
    assert 0 < len(page.selection) < len(selected_tracks) and page.series[0].label == "record = rec1"
    page.kind.setCurrentIndex(page.kind.findData("histogram"))
    page.replot()
    assert np.sum(page.series[0].count) == len(page.selection)
    label = page.figure.axes[0].get_ylabel()
    page.norm.setCurrentIndex(page.norm.findData("fraction"))
    page.redraw()
    assert page.figure.axes[0].get_ylabel() == label and np.sum(page.series[0].y) == len(page.selection)
    page.replot()
    assert page.figure.axes[0].get_ylabel() != label and np.isclose(np.sum(page.series[0].y), 1)
    page.columns_text.setPlainText("speed2 = 2*v")  # своя колонка — сразу в списках колонок
    page.replot()
    assert page.x_column.findData("speed2") >= 0 and not page.columns_info.text()
    page.kind.setCurrentIndex(page.kind.findData("binned"))
    page.x_column.setCurrentIndex(page.x_column.findData("x"))
    page.y_column.setCurrentIndex(page.y_column.findData("speed2"))
    page.curve_formula.setText("a + b*x")  # своя кривая: подогнать прямую к |v|(x)
    page.curve_mode.setCurrentIndex(page.curve_mode.findData("fit"))
    page.log_y.setChecked(True)
    page.y_from.setText("0.1")
    page.replot()
    (name, result), = page.fits
    v_true = 2 * np.hypot(VELOCITY[0], VELOCITY[1]) * SCALE / 1000 * FPS
    assert result.ok and np.isclose(result.values["a"], v_true, rtol=0.05) and abs(result.values["b"]) < 0.01
    assert "R²" in page.fit_info.text() and page.figure.axes[0].get_yscale() == "log"

    page.export(tmp_path / "selection.csv", "selection")
    page.export(tmp_path / "series.csv", "series")
    page.export(tmp_path / "project.lml", "labplot")
    assert all((tmp_path / name).stat().st_size > 0 for name in ("selection.csv", "series.csv", "project.lml"))

    again = AnalysisPage(tmp_path / "experiments")  # настройки — в файл и обратно: та же картинка
    again.set_state(json.loads(json.dumps(page.state())))
    assert len(again.selection) == len(page.selection) and len(again.series) == len(page.series)
    assert np.allclose(again.fits[0][1].values["a"], result.values["a"])

    # разделение: цвет — по одной колонке, маркер — по другой, графики рядом — по третьей; вид кривых
    page.curve_mode.setCurrentIndex(page.curve_mode.findData("off"))
    page.log_y.setChecked(False)
    page.y_from.setText("")
    for row in list(page.rows):
        page._remove_condition(row)
    page.color_by.setCurrentIndex(page.color_by.findData("record"))
    page.marker_by.setCurrentIndex(page.marker_by.findData("r"))
    page.replot()
    n_r = len(page.selection.unique("r"))
    assert n_r > 1 and len(page.drawn) == n_r and len({d.marker for d in page.drawn}) == n_r
    assert f"маркер и линия — r ({n_r})" in page.summary.text() and page.curve_table.rowCount() == n_r
    page.marker_by.setCurrentIndex(page.marker_by.findData(""))
    page.facet_by.setCurrentIndex(page.facet_by.findData("r"))
    page.replot()
    shown = [ax for ax in page.figure.axes if ax.axison]
    assert len(shown) == n_r and len({d.panel for d in page.drawn}) == n_r
    page.color_by.setCurrentIndex(page.color_by.findData("r"))
    page.facet_by.setCurrentIndex(page.facet_by.findData(""))
    page.replot()
    hidden = page.drawn[0].key
    page.set_style(hidden, visible=False)
    page.set_style(page.drawn[-1].key, color="#ff0000", label="своя подпись")
    page.replot()
    assert all(d.key != hidden for d in page.visible) and len(page.visible) < len(page.drawn)
    assert hidden not in set(page.series_table()["series"]) and not any(
        name.endswith("| " + hidden) for name in page.series_table()["series"])
    labels = {t.get_text() for ax in page.figure.axes if ax.get_legend() for t in ax.get_legend().get_texts()}
    assert "своя подпись" in labels

    # разделение по интервалам r: несколько кривых на одном графике; пересчёт — по кнопке
    r = page.selection.columns["r"]
    page.color_by.setCurrentIndex(page.color_by.findData("r"))
    color = page.split_rows["color"]
    color.mode.setCurrentIndex(color.mode.findData("equal"))
    color.count.setText("2")
    page.replot()
    assert 1 < len(page.drawn) <= 2 and all(d.key.startswith("r ") and "…" in d.key for d in page.drawn)
    assert "цвет — r по интервалам (2)" in page.summary.text()
    assert not page.auto_replot.isChecked()  # «строить сразу» по умолчанию снят
    before = [(d.key, d.series.y.size) for d in page.drawn]
    color.count.setText("3")  # расчётная правка без кнопки ничего не пересчитывает
    page.timer.stop()
    assert [(d.key, d.series.y.size) for d in page.drawn] == before
    assert "Перестроить график" in page.replot_hint.text() and not page.replot_hint.isHidden()
    page.replot()
    assert "цвет — r по интервалам (3)" in page.summary.text() and page.replot_hint.isHidden()
    color.mode.setCurrentIndex(color.mode.findData("edges"))  # свои границы: пустые — сообщение, не падение
    color.boundaries.setText("")
    page.replot()
    assert page.curve_table.rowCount() == 0 and "границ" in page.summary.text()
    color.boundaries.setText(f"{float(r.min()) - 1:g}, {(float(r.min()) + float(r.max())) / 2:g}, "
                             f"{float(r.max()) + 1:g}")
    page.replot()
    assert len(page.drawn) == 2 and "по своим границам (2)" in page.summary.text()
    page.color_by.setCurrentIndex(page.color_by.findData(""))
    color.mode.setCurrentIndex(color.mode.findData("values"))
    page.facet_by.setCurrentIndex(page.facet_by.findData("r"))  # графики рядом по полосам r
    facet = page.split_rows["facet"]
    facet.mode.setCurrentIndex(facet.mode.findData("equal"))
    facet.count.setText("2")
    page.replot()
    assert len({d.panel for d in page.drawn}) == 2 and all("…" in d.panel for d in page.drawn)
    facet.mode.setCurrentIndex(facet.mode.findData("values"))
    page.facet_by.setCurrentIndex(page.facet_by.findData(""))
    page.color_by.setCurrentIndex(page.color_by.findData("r"))
    color.mode.setCurrentIndex(color.mode.findData("equal"))
    color.boundaries.setText("")
    color.count.setText("2")
    page.replot()

    third = AnalysisPage(tmp_path / "experiments")  # вид кривых и разделение — в файл и обратно
    third.set_state(json.loads(json.dumps(page.state())))
    assert third.styles == page.styles and len(third.visible) == len(page.visible)
    assert third.split_rows["color"].mode.currentData() == "equal"
    assert third.split_rows["color"].count.text() == "2"
    assert third.auto_replot.isChecked() == page.auto_replot.isChecked()
    old_file = page.state()
    old_file["combos"]["series_by"] = old_file["combos"].pop("color_by")  # файл настроек прежнего вида
    for name in ("marker_by", "facet_by"):
        old_file["combos"].pop(name)
    old_file.pop("splits")
    old_file["checks"].pop("auto_replot")
    fourth = AnalysisPage(tmp_path / "experiments")
    fourth.set_state(old_file)
    assert fourth.color_by.currentData() == "r"
    assert fourth.split_rows["color"].mode.currentData() == "values"  # старый файл — по значениям
    for widget in (page, again, third, fourth):
        widget.close()
    assert not fourth.auto_replot.isChecked()


def _source_experiment(root: Path) -> Path:
    """Эксперимент-образец для создания нового: settings.py, thresholds.py."""
    source = root / "experiments" / "old"
    source.mkdir(parents=True)
    (source / "settings.py").write_bytes((
        "# эксперимент-образец\n"
        'IMAGES_DIR = "C:/old"  # кадры\n'
        'TABLE_FILE = "C:/old/table.xlsx"  # таблица\n'
        'OUTPUT_DIR = "C:/old/results"  # результаты\n\n'
        "CONDITIONS = [1]  # номера условий\n"
        'RECORDS = ["F40_1"]  # имена записей\n\n'
        "SCALE_MM_PER_PX = 0.05  # масштаб\n"
        'FPS = "fps"  # кадров в секунду\n'
        'SURFACE_ROW = "surface_row"  # строка воды\n'
        "BACKGROUND_FRAME = 2  # фон\n"
        "ERASE_REGIONS = []\n"
        'MATLAB_RESULTS_DIR = "C:/old/matlab"  # результаты MATLAB\n').encode("utf-8"))
    (source / "thresholds.py").write_bytes(b"RIM_CLOSE_RADIUS = 5  # px\n")
    return source


def _images_folder(root: Path) -> Path:
    """Папка кадров: две подпапки-записи с картинками и папка без картинок."""
    images = root / "images"
    for record, image in (("recA", "a_0001.jpg"), ("recB", "b_0001.png")):
        (images / record).mkdir(parents=True)
        (images / record / image).write_bytes(b"")
    (images / "notes").mkdir()
    (images / "notes" / "readme.txt").write_text("не кадры", encoding="utf-8")
    return images


def test_new_experiment_copies_source_makes_settings_and_table(tmp_path):
    source = _source_experiment(tmp_path)
    images = _images_folder(tmp_path)
    experiments, table, output = tmp_path / "experiments", tmp_path / "new" / "records.xlsx", tmp_path / "new" / "results"
    folder = create_experiment(experiments, "fresh", images, table, output, "old")

    assert folder == experiments / "fresh" and folder.is_dir()
    assert (folder / "thresholds.py").read_bytes() == (source / "thresholds.py").read_bytes()
    text = (folder / "settings.py").read_text(encoding="utf-8")
    assert text.splitlines()[0].startswith("# Эксперимент «fresh» — создан")
    assert "\n# MATLAB_RESULTS_DIR" in text and "\nMATLAB_RESULTS_DIR" not in text
    settings = SettingsFile(folder / "settings.py").values()
    assert (settings["IMAGES_DIR"], settings["TABLE_FILE"], settings["OUTPUT_DIR"]) == (
        str(images), str(table), str(output))
    assert settings["CONDITIONS"] == [] and settings["RECORDS"] == []  # образец не ограничивает записи
    assert settings["FPS"] == "fps" and settings["SCALE_MM_PER_PX"] == 0.05  # остальное — из образца

    headers, descriptions, rows = read_table(table)
    assert headers == ["cond_num", "rec_name", "images_path_side", "start_frame", "fin_frame", "rim",
                       "c_x", "c_y", "fps", "surface_row"]
    assert descriptions["rec_name"] == "имя записи" and descriptions["surface_row"]
    assert [(row.values["rec_name"], row.values["images_path_side"]) for row in rows] == [
        ("recA", "recA"), ("recB", "recB")]  # папка без картинок в таблицу не попала
    assert read_records(table)[0].path == "recA"
    assert output.is_dir()  # папка результатов создана


def test_new_experiment_keeps_existing_table_and_reports_bad_values(tmp_path):
    _source_experiment(tmp_path)
    images = _images_folder(tmp_path)
    experiments = tmp_path / "experiments"
    table = tmp_path / "existing.xlsx"
    workbook = Workbook()
    workbook.active.append(["rec_name", "images_path_side"])
    workbook.active.append([None, None])
    workbook.active.append(["recX", "recX"])
    workbook.save(table)
    before = table.read_bytes()
    create_experiment(experiments, "fresh", images, table, tmp_path / "out", "old")
    assert table.read_bytes() == before  # существующая таблица не тронута

    with pytest.raises(ValueError):
        create_experiment(experiments, "bad name", images, tmp_path / "t.xlsx", tmp_path / "out2", "old")
    with pytest.raises(FileExistsError):
        create_experiment(experiments, "fresh", images, tmp_path / "t2.xlsx", tmp_path / "out3", "old")


def test_new_experiment_dialog_creates_files_without_screen(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # окно без экрана
    from PySide6.QtWidgets import QApplication, QDialog

    from app.new_experiment import NewExperimentDialog

    application = QApplication.instance() or QApplication([])  # noqa: F841 — нужно окну
    _source_experiment(tmp_path)
    images = _images_folder(tmp_path)
    experiments = tmp_path / "experiments"
    dialog = NewExperimentDialog(experiments, ["old"], "old")
    dialog.name_edit.setText("fresh")  # таблица и папка результатов подставляются по имени
    default_table = Path(dialog.table_edit.text())
    assert default_table.name == "records.xlsx" and default_table.parent.name == "fresh"
    dialog.images_edit.setText(str(images))
    dialog.output_edit.setText(str(tmp_path / "out"))
    assert dialog.create() and dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.created == "fresh" and dialog.source_name == "old" and dialog.table_created
    assert (experiments / "fresh" / "settings.py").is_file() and dialog.make_current.isChecked()
    assert read_records(experiments / "fresh" / "records.xlsx")[0].name == "recA"

    bad = NewExperimentDialog(experiments, ["old"], "old")
    bad.name_edit.setText("bad name")
    bad.images_edit.setText(str(images))
    assert not bad.create() and "Имя" in bad.error.text()
    bad.close()


def test_check_painter_toggles_by_row_click_drag_and_shift():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # окно без экрана
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QListWidget, QListWidgetItem

    from app.jobs_page import CheckPainter

    application = QApplication.instance() or QApplication([])  # noqa: F841 — нужно окну
    view = QListWidget()
    for k in range(6):
        item = QListWidgetItem(f"запись {k}")
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Unchecked)
        view.addItem(item)
    view.resize(300, 300)
    view.show()
    CheckPainter(view)
    left, none, shift = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier

    def at(row: int):
        return view.visualItemRect(view.item(row)).center()  # середина строки — по тексту, не по квадратику

    def checked() -> list[bool]:
        return [view.item(k).checkState() == Qt.CheckState.Checked for k in range(6)]

    QTest.mouseClick(view.viewport(), left, none, at(0))  # щелчок по тексту строки
    assert checked() == [True, False, False, False, False, False]
    QTest.mousePress(view.viewport(), left, none, at(1))  # протянуть с зажатой кнопкой по строкам 1–3
    QTest.mouseMove(view.viewport(), at(2))
    QTest.mouseMove(view.viewport(), at(3))
    QTest.mouseRelease(view.viewport(), left, none, at(3))
    assert checked() == [True, True, True, True, False, False]
    QTest.mouseClick(view.viewport(), left, shift, at(5))  # Shift — все строки от прошлого щелчка (1) до 5
    assert checked() == [True] * 6
    QTest.mouseClick(view.viewport(), left, none, at(0))  # повторный щелчок снимает
    assert checked()[0] is False
    view.close()
