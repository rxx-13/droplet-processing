"""Сохранение рассчитанных значений формул XLSX при точечных правках таблицы."""

import io
import posixpath
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.utils.cell import coordinate_to_tuple, range_boundaries

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
# Для прочих функций нельзя исключить зависимость от имени книги, внешних данных или скрытой ссылки.
DIRECT_FUNCTIONS = set("ABS AND AVERAGE COUNT COUNTA IF IFERROR INT MAX MEDIAN MIN MOD NOT OR PI POWER "
                       "PRODUCT ROUND ROUNDDOWN ROUNDUP SIGN SQRT SUM SUMIF SUMIFS TRUNC".split())


def _sheets(book: ZipFile) -> dict[str, str]:
    """Имена листов и пути их XML внутри архива книги."""
    relationships = ET.fromstring(book.read("xl/_rels/workbook.xml.rels"))
    targets = {link.attrib["Id"]: link.attrib["Target"] for link in relationships}
    workbook = ET.fromstring(book.read("xl/workbook.xml"))
    return {sheet.attrib["name"]: posixpath.normpath(posixpath.join("xl", targets[sheet.attrib[REL + "id"]])).lstrip("/")
            for sheet in workbook.find(NS + "sheets")}


def _references(formula: object, sheet: str) -> list[tuple[str, tuple]] | None:
    """Прямые ссылки формулы на ячейки или None, если зависимости нельзя установить."""
    if not isinstance(formula, str):
        return None
    references = []
    try:
        for token in Tokenizer(formula).items:
            if token.type == "FUNC" and token.subtype == "OPEN" and token.value[:-1].upper() not in DIRECT_FUNCTIONS:
                return None
            if token.type != "OPERAND" or token.subtype != "RANGE":
                continue
            target, sep, ref = token.value.rpartition("!")
            if not re.fullmatch(r"\$?[A-Za-z]{1,3}\$?[1-9]\d*(:\$?[A-Za-z]{1,3}\$?[1-9]\d*)?", ref):
                return None
            target = target.strip("'").replace("''", "'") if sep else sheet
            if "[" in target or ":" in target:
                return None
            references.append((target.casefold(), range_boundaries(ref)))
    except (TokenizerError, ValueError):
        return None
    return references


def restore_formula_cache(original: bytes, updated: bytes, workbook, edited: set[tuple[str, int, int]]) -> bytes:
    """Перенести кэш формул, у которых правки не затронули прямые или транзитивные зависимости."""
    if not edited:
        return updated
    with ZipFile(io.BytesIO(original)) as before, ZipFile(io.BytesIO(updated)) as after:
        formulas, caches = {}, {}
        dirty = {(name.casefold(), row, col) for name, row, col in edited}
        original_sheets = _sheets(before)
        for sheet in workbook.worksheets:
            for cell in ET.fromstring(before.read(original_sheets[sheet.title])).iter(NS + "c"):
                if cell.find(NS + "f") is None:
                    continue
                row, col = coordinate_to_tuple(cell.attrib["r"])
                key = sheet.title.casefold(), row, col
                if key in dirty:
                    continue
                formulas[key] = _references(sheet.cell(row, col).value, sheet.title)
                value = cell.findtext(NS + "v")
                if value and cell.attrib.get("t") != "s":
                    caches[key] = value, cell.attrib.get("t", "n")
        if not caches:
            return updated

        while True:
            invalid = set()
            for key, references in formulas.items():
                if key in dirty:
                    continue
                if references is None or any(
                    source == sheet and min_col <= col <= max_col and min_row <= row <= max_row
                    for source, (min_col, min_row, max_col, max_row) in references for sheet, row, col in dirty
                ):
                    invalid.add(key)
            if not invalid:
                break
            dirty.update(invalid)

        paths = {path: name.casefold() for name, path in _sheets(after).items()}
        result = io.BytesIO()
        with ZipFile(result, "w") as new:
            for member in after.infolist():
                xml = after.read(member)
                if (sheet := paths.get(member.filename)) is not None:
                    tree = ET.fromstring(xml)
                    restored = False
                    for cell in tree.iter(NS + "c"):
                        if cell.find(NS + "f") is None:
                            continue
                        key = sheet, *coordinate_to_tuple(cell.attrib["r"])
                        if key in dirty or key not in caches:
                            continue
                        value, kind = caches[key]
                        cached = cell.find(NS + "v")
                        if cached is None:
                            cached = ET.SubElement(cell, NS + "v")
                        cached.text = value
                        cell.set("t", kind)
                        restored = True
                    if restored:
                        xml = ET.tostring(tree, encoding="utf-8")
                new.writestr(member, xml)
    return result.getvalue()
