import os, re, json, uuid
import ctypes
import stat
from contextlib import contextmanager
from collections import Counter
from pathlib import Path
from datetime import datetime

def natural(text):
    return [int(part) if part.isdecimal() else part.casefold()
            for part in re.split(r'(\d+)', text)]


def name_for(p, i, c):
    stem = apply_rule(p, p.stem, i, c)
    if not stem:
        raise ValueError('空の名前')
    return stem + p.suffix


def apply_rule(p, stem, i, c):
    mode = c.get('mode', 'なし')
    a, b = c.get('a', ''), c.get('b', '')
    if mode in ('置換', '削除') and a:
        substitute = b if mode == '置換' else ''
        stem = re.sub(re.escape(a), lambda _: substitute, stem,
                      flags=0 if c.get('case') else re.I)
    elif mode == '先頭追加':
        stem = a + stem
    elif mode == '末尾追加':
        stem += a
    elif mode == '全面変更':
        stem = a
    elif mode in ('先頭削除', '末尾削除', '位置挿入'):
        argument = b if mode == '位置挿入' else a
        try:
            offset = int(argument)
        except ValueError as exc:
            raise ValueError('削除する文字数または挿入位置を整数で入力してください') from exc
        if mode == '先頭削除':
            stem = stem[offset:]
        elif mode == '末尾削除':
            stem = stem[:max(0, len(stem) - offset)]
        else:
            stem = stem[:offset] + a + stem[offset:]
    if c.get('number'):
        number = str(c['start'] + i * c['step']).zfill(c['digits'])
        custom_text = c.get('number_text')
        if custom_text is not None:
            if not custom_text.strip():
                raise ValueError('連番に付ける新しい文字列を入力してください')
            stem = custom_text
        if c['keep'] or custom_text is not None:
            stem = c['sep'].join((number, stem) if c['front'] else (stem, number))
        else:
            stem = number
    if c.get('date'):
        kind = c['datekind']
        if kind in ('作成日', '更新日'):
            st = p.stat()
            timestamp = getattr(st, 'st_birthtime', st.st_ctime) if kind == '作成日' else st.st_mtime
            date = datetime.fromtimestamp(timestamp)
        elif kind == '任意':
            date = datetime.fromisoformat(c['custom'])
        else:
            date = c.get('_today') or datetime.now()
        date_text = date.strftime(c['format'])
        stem = c['datesep'].join((date_text, stem) if c['datefront'] else (stem, date_text))
    return stem


def key(p):
    return os.path.abspath(p).casefold()


def identity(p):
    st = p.stat()
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]


def reject_links(path, *, include_file=True):
    paths = (path, *path.parents) if include_file else path.parents
    for component in reversed(paths):
        info = component.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError(f'リンクまたはジャンクションは対象外です: {component}')


def check_access(path, directory=False):
    if os.name == 'nt':
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        open_file = kernel.CreateFileW
        open_file.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        open_file.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        # FILE_ADD_FILE for the parent, DELETE access for renaming a file.
        access = 2 if directory else 0x10000
        flags = 0x02000000 if directory else 0
        handle = open_file(str(path), access, 7, None, 3, flags, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        kernel.CloseHandle(handle)
    elif directory and not os.access(path, os.W_OK | os.X_OK):
        raise PermissionError(f'書き込み・検索権限がありません: {path}')


TEMPORARY_PREFIX = '.r'
TEMPORARY_ID_LENGTH = 32


def path_too_long(path):
    return len(str(path.absolute()).encode('utf-16-le')) // 2 >= 260


def filename_error(name):
    reserved = r'CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³]'
    if not name or re.search(r'[\\/:*?"<>|\x00-\x1f]', name):
        return '空の名前、禁止文字、または制御文字が含まれています'
    if name.endswith((' ', '.')):
        return '名前の末尾に空白またはピリオドがあります'
    if re.fullmatch(reserved, name.split('.')[0].rstrip(), re.I):
        return 'Windowsの予約名です'
    if len(name.encode('utf-16-le')) // 2 > 255:
        return '名前が255 UTF-16単位を超えています'
    return ''


def validation_errors(pairs):
    sources = Counter(key(a) for a, _ in pairs)
    targets = Counter(key(b) for _, b in pairs)
    moving = {key(a): a for a, b in pairs if str(a) != str(b)}
    directories = {}
    errors = {}
    for index, (a, b) in enumerate(pairs):
        try:
            reject_links(a)
            if not a.is_file():
                raise ValueError('対象は通常ファイルではありません')
            if sources[key(a)] > 1:
                raise ValueError('同じ変更元が複数あります')
            if a.parent != b.parent:
                raise ValueError('別フォルダーには変更できません')
            reason = filename_error(b.name)
            if reason:
                raise ValueError(reason)
            if path_too_long(b):
                raise ValueError('パスが長すぎます（260 UTF-16単位以上）')
            if targets[key(b)] > 1:
                raise ValueError('変更先が他の対象行と重複しています')
            if str(a) == str(b):
                continue
            if path_too_long(a.parent / (TEMPORARY_PREFIX + '0' * TEMPORARY_ID_LENGTH)):
                raise ValueError('仮名を作成するためのパスが長すぎます')
            if a.parent not in directories:
                try:
                    check_access(a.parent, directory=True)
                    entries = {}
                    for entry in a.parent.iterdir():
                        entries.setdefault(key(entry), []).append(entry)
                    directories[a.parent] = entries
                except OSError as exc:
                    directories[a.parent] = exc
            entries = directories[a.parent]
            if isinstance(entries, OSError):
                raise ValueError(f'保存先フォルダーを変更できません: {entries}')
            planned_source = moving.get(key(b))
            occupied = entries.get(key(b), ())
            if occupied and (planned_source is None or any(
                str(entry.absolute()) != str(planned_source.absolute()) for entry in occupied
            )):
                raise ValueError('既存のファイルまたはフォルダーと衝突します')
            try:
                check_access(a)
            except OSError as exc:
                raise ValueError(f'変更元へのアクセスが拒否されたか、使用中です: {exc}') from exc
        except (OSError, ValueError) as exc:
            errors[index] = f'{exc}\n変更元: {a}\n変更先: {b}'
    return errors


def validate(pairs):
    errors = validation_errors(list(pairs))
    if errors:
        raise ValueError('\n\n'.join(errors.values()))


def move(a, b):
    if os.name == 'nt':
        os.rename(a, b)
        return
    # Linux test environment. Atomic rename with no replacement.
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    if rename(-100, os.fsencode(a), -100, os.fsencode(b), 1):
        code = ctypes.get_errno()
        raise OSError(code, f'{os.strerror(code)}: {a} → {b}')


class Engine:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.log = self.folder / 'journal.json'
        self.history = self.folder / 'history.json'

    @contextmanager
    def lock(self):
        with (self.folder / 'operation.lock').open('a+b') as handle:
            try:
                if os.name == 'nt':
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError('別のウィンドウで処理中です') from exc
            yield

    def save(self, path, data):
        tmp = path.with_suffix('.tmp')
        with tmp.open('w', encoding='utf8') as handle:
            json.dump(data, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)

    def read(self, path):
        return json.loads(path.read_text(encoding='utf8'))

    def run(self, pairs, undo=False, *, expected=None):
        with self.lock():
            self._run(pairs, undo, expected)

    def _run(self, pairs, undo=False, expected=None, *, metadata=None, progress=None, cancelled=None):
        if self.log.exists():
            raise RuntimeError(f'先に中断した処理を復元してください: {self.log}')
        pairs = [(a.absolute(), b.absolute()) for a, b in pairs]
        validate(pairs)
        rows = []
        for a, b in pairs:
            if str(a) == str(b):
                continue
            current_identity = identity(a)
            if expected is not None and current_identity != expected[str(a)]:
                raise ValueError(f'ファイルの同一性を確認できません: {a}')
            temporary = a.parent / (TEMPORARY_PREFIX + uuid.uuid4().hex)
            rows.append(dict(a=str(a), b=str(b), t=str(temporary), identity=current_identity))
        if not rows:
            return
        journal = dict(phase='rename', undo=undo, rows=rows)
        journal.update(metadata or {})
        self.save(self.log, journal)
        try:
            self._started(journal)
            completed = 0
            for source, target in [('a', 't'), ('t', 'b')]:
                for row in rows:
                    if cancelled and cancelled():
                        raise RuntimeError('処理を中止しました')
                    self.checked_move(Path(row[source]), Path(row[target]), row)
                    completed += 1
                    if progress:
                        progress(completed, len(rows) * 2)
            if cancelled and cancelled():
                raise RuntimeError('処理を中止しました')
            journal['phase'] = 'commit'
            self.save(self.log, journal)
        except Exception as exc:
            try:
                self._recover(str(exc))
            except Exception as recovery:
                self._recovery_failed(journal, f'{exc}\n{recovery}')
                raise RuntimeError(f'{exc}\n復元を完了できません: {recovery}\n記録: {self.log}') from exc
            raise RuntimeError(f'{exc}\n中断した変更を復元しました。') from exc
        self._commit(journal)

    def _started(self, journal):
        pass

    def _rolled_back(self, journal, error):
        pass

    def _recovery_failed(self, journal, error):
        pass

    def checked_move(self, source, target, row):
        reject_links(source)
        if identity(source) != row['identity']:
            raise ValueError(f'ファイルの同一性を確認できません: {source}')
        try:
            move(source, target)
        except OSError as exc:
            raise OSError(f'{source} → {target}\n{exc}') from exc

    def _commit(self, journal):
        if journal['undo']:
            self.history.unlink(missing_ok=True)
        else:
            self.save(self.history, journal['rows'])
        self.log.unlink()

    def recover(self):
        with self.lock():
            return self._recover()

    def _recover(self, error='異常終了から復元しました'):
        if not self.log.exists():
            return False
        journal = self.read(self.log)
        if isinstance(journal, list):
            journal = dict(phase='rename', rows=journal)
        if journal['phase'] == 'commit':
            self._commit(journal)
            return True
        if journal['phase'] != 'rename':
            raise ValueError('不明な復元記録形式です')
        directories = {}
        located = []
        for row in journal['rows']:
            a, t, b = (Path(row[field]) for field in ('a', 't', 'b'))
            if a.parent != b.parent or a.parent != t.parent or not a.is_absolute():
                raise ValueError('復元記録のパスが不正です')
            if a.parent not in directories:
                reject_links(a.parent)
                directories[a.parent] = {p.name: p for p in a.parent.iterdir()}
            entries = directories[a.parent]
            matches = []
            for name in dict.fromkeys((a.name, t.name, b.name)):
                path = entries.get(name)
                if path is not None and not path.is_symlink() and identity(path) == row['identity']:
                    matches.append(path)
            if len(matches) != 1:
                raise ValueError(f'ファイルの現在位置を一意に特定できません: {a}')
            located.append((matches[0], a, t, row))
        staging = {str(current) for current, a, t, _ in located if str(current) not in (str(a), str(t))}
        for current, a, t, _ in located:
            entries = directories[a.parent]
            if a.name in entries and str(current) != str(a) and str(a) not in staging:
                raise FileExistsError(f'復元先に別のファイルがあります: {a}')
            if str(current) not in (str(a), str(t)) and t.name in entries:
                raise FileExistsError(f'一時名に別のファイルがあります: {t}')
        # Stage finalized files first so swaps and cycles can be reversed.
        for current, a, t, row in located:
            if str(current) not in (str(a), str(t)):
                self.checked_move(current, t, row)
        for current, a, t, row in located:
            if str(current) != str(a):
                self.checked_move(t, a, row)
        self._rolled_back(journal, error)
        self.log.unlink()
        return True

    def undo(self):
        with self.lock():
            if not self.history.exists():
                raise ValueError('取り消せる変更履歴がありません')
            rows = self.read(self.history)
            self._run(
                [(Path(row['b']), Path(row['a'])) for row in rows],
                undo=True,
                expected={str(Path(row['b']).absolute()): row['identity'] for row in rows},
            )
