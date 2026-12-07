import csv
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile

from openpyxl import Workbook, load_workbook

from engine import filename_error, identity, key, move, reject_links, validation_errors
from file_scanner import is_link, scan


COLUMNS = ('保存場所または相対パス', '変更前ファイル名', '変更後ファイル名', '処理対象', '備考')
ENCODINGS = ('utf-8-sig', 'utf-8', 'cp932')
FORMATS = {'.xlsx', '.csv'}
FORMULA = object()


def sheets(path):
    if Path(path).suffix.lower() != '.xlsx':
        return []
    book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    try:
        return book.sheetnames
    finally:
        book.close()


def rows_from(path, *, sheet=None, encoding='utf-8-sig', cancelled=lambda: False, progress=None, limit=None):
    suffix = Path(path).suffix.lower()
    if suffix == '.csv':
        if encoding not in ENCODINGS:
            raise ValueError('対応していない文字コードです')
        with open(path, encoding=encoding, newline='') as handle:
            rows = []
            for row in csv.reader(handle):
                if cancelled():
                    raise RuntimeError('読み込みを中止しました')
                rows.append(row)
                if limit is not None and len(rows) >= limit:
                    break
                if progress and len(rows) % 200 == 0:
                    progress(len(rows), 0)
        if rows and rows[0]:
            rows[0][0] = rows[0][0].removeprefix('\ufeff')
        return rows
    if suffix != '.xlsx':
        raise ValueError('対応形式は .xlsx と .csv です')
    book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    try:
        result = []
        for row in book[sheet or book.sheetnames[0]].iter_rows():
            if cancelled():
                raise RuntimeError('読み込みを中止しました')
            result.append([FORMULA if cell.data_type == 'f' else cell.value for cell in row])
            if limit is not None and len(result) >= limit:
                break
            if progress and len(result) % 200 == 0:
                progress(len(result), 0)
        return result
    finally:
        book.close()


def csv_safe(value):
    if isinstance(value, str) and (value.lstrip().startswith(('=', '+', '-', '@', '＝', '＋', '－', '＠')) or value.startswith(('\t', '\r', '\n'))):
        return "'" + value
    return value


def export(path, headers, rows, *, encoding='utf-8-sig'):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in FORMATS:
        raise ValueError('対応形式は .xlsx と .csv です')
    with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        if suffix == '.csv':
            if encoding not in ENCODINGS:
                raise ValueError('対応していない文字コードです')
            with temporary.open('w', encoding=encoding, newline='') as handle:
                writer = csv.writer(handle)
                writer.writerow([csv_safe(v) for v in headers])
                writer.writerows([csv_safe(v) for v in row] for row in rows)
        else:
            book = Workbook(write_only=True)
            grid = book.create_sheet('ファイル名変更')
            from openpyxl.cell import WriteOnlyCell
            from itertools import chain
            for row in chain((headers,), rows):
                cells = []
                for value in row:
                    cell = WriteOnlyCell(grid, value=value)
                    if isinstance(value, str):
                        cell.data_type = 's'
                    cells.append(cell)
                grid.append(cells)
            book.save(temporary)
        # Publish only if the destination is free. The original export is never overwritten.
        move(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def confined_folder(root, text, before):
    path = Path(text.replace('\\', '/'))
    win = PureWindowsPath(text)
    if '..' in path.parts or (win.drive and not path.is_absolute()) or text.startswith(('//', '\\\\')):
        raise ValueError('対象フォルダー外のパスは指定できません')
    candidate = path if path.is_absolute() else root / path
    try:
        relative = candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError('対象フォルダー外のパスは指定できません') from exc
    reject_links(root)
    current = root
    for part in relative.parts:
        current = current / part
        if is_link(current):
            raise ValueError('リンクまたはジャンクションは対象外です')
    if candidate.name.casefold() == before.casefold() and candidate.is_file():
        return candidate.parent
    return candidate


def mapping(root, rows, columns, *, cancelled=lambda: False, progress=None):
    root = Path(root).absolute()
    files, scan_errors = scan(root, recursive=True, hidden_files=True, hidden_folders=True,
                              deduplicate=False, cancelled=cancelled, progress=progress)
    by_name = {}
    for path in files:
        by_name.setdefault(path.name.casefold(), []).append(path)
    errors = {f'検索 {i}': error for i, error in enumerate(scan_errors, 1)}
    pairs, lines, excluded = [], [], []
    seen = set()
    for line, row in enumerate(rows, 2):
        if cancelled():
            raise RuntimeError('読み込みを中止しました')
        if not any(value is not None and str(value).strip() for value in row):
            continue

        def value(field):
            pos = columns[field]
            return '' if pos is None or pos >= len(row) or row[pos] is None else str(row[pos])

        try:
            if any(pos is not None and pos < len(row) and row[pos] is FORMULA for pos in columns):
                raise ValueError('数式セルは対応表に使用できません')
            before, after = value(1), value(2)
            enabled = value(3).strip().casefold()
            if enabled not in ('', '1', 'true', 'yes', '対象', '○', '0', 'false', 'no', '対象外', '×'):
                raise ValueError('処理対象の値が不正です')
            reason = filename_error(before) or (filename_error(after) if enabled not in ('0','false','no','対象外','×') else '')
            if reason:
                raise ValueError(reason)
            origin = value(0)
            candidates = by_name.get(before.casefold(), [])
            if origin:
                folder = confined_folder(root, origin, before)
                candidates = [p for p in candidates if key(p.parent) == key(folder)]
            if len(candidates) != 1:
                raise ValueError('対象ファイルが存在しません' if not candidates else '対象ファイルを一意に特定できません')
            source = candidates[0]
            reject_links(source)
            file_identity = identity(source)
            source_key = tuple(file_identity[:2]) if file_identity[1] else key(source)
            if source_key in seen:
                raise ValueError('変更元が重複しています')
            seen.add(source_key)
            if enabled in ('0', 'false', 'no', '対象外', '×'):
                excluded.append(source)
                continue
            if Path(after).suffix.casefold() != source.suffix.casefold():
                raise ValueError('拡張子は変更できません')
            if source.suffix:
                after = after[:-len(source.suffix)] + source.suffix
            pairs.append((source, source.with_name(after)))
            lines.append(line)
        except (OSError, ValueError) as exc:
            errors[line] = str(exc)
    for index, error in validation_errors(pairs).items():
        errors[lines[index]] = error
    return pairs, excluded, errors
