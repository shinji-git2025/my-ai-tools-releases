from contextlib import closing, contextmanager
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3
import uuid

from engine import Engine, identity, key, validate
from preset_manager import write_json


class HistoryEngine(Engine):
    def __init__(self, folder):
        super().__init__(folder)
        self.database = self.folder / 'history.db'
        self.journal_folder = self.folder / 'journal'
        self.journal_folder.mkdir(exist_ok=True)
        old_log = self.log
        self.log = self.journal_folder / 'journal.json'
        with self.connection() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS operations (
                    sequence INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL,
                    date TEXT NOT NULL, status TEXT NOT NULL, error TEXT NOT NULL,
                    preset TEXT NOT NULL, rules TEXT NOT NULL, folders TEXT NOT NULL,
                    rows TEXT NOT NULL, original TEXT, restored INTEGER NOT NULL DEFAULT 0,
                    deleted INTEGER NOT NULL DEFAULT 0,
                    target_count INTEGER NOT NULL DEFAULT 0,
                    success_count INTEGER NOT NULL DEFAULT 0,
                    failure_count INTEGER NOT NULL DEFAULT 0
                )
            """)
        if old_log.exists() or self.history.exists():
            with self.lock():
                if old_log.exists():
                    if self.log.exists():
                        raise ValueError('新旧両方の中断記録があります')
                    old_log.rename(self.log)
                self.migrate()

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def migrate(self):
        if not self.history.exists():
            return
        rows = self.read(self.history)
        self.check_rows(rows)
        backup = self.history.with_name('history.json.bak')
        if backup.exists() and self.read(backup) != rows:
            backup = self.history.with_name(f'history-{uuid.uuid4().hex}.json.bak')
        if not backup.exists():
            write_json(backup, rows)
        digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
        self.record(dict(rows=rows, id='legacy-' + digest,
                         date=datetime.fromtimestamp(self.history.stat().st_mtime).astimezone().isoformat()), '成功')
        self.history.unlink()

    @staticmethod
    def check_rows(rows):
        if not isinstance(rows, list) or not rows:
            raise ValueError('変更履歴の形式が不正です')
        for row in rows:
            if (not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in ('a', 'b'))
                    or not isinstance(row.get('identity'), list) or len(row['identity']) != 4
                    or any(type(part) is not int for part in row['identity'])):
                raise ValueError('変更履歴の項目が不正です')
            a, b = (Path(row[k]) for k in ('a', 'b'))
            if not a.is_absolute() or not b.is_absolute() or a.parent != b.parent:
                raise ValueError('変更履歴のパスが不正です')
            if a.suffix != b.suffix:
                raise ValueError('変更履歴の拡張子が一致しません')

    def record(self, journal, status, error=''):
        rows = journal['rows']
        folders = sorted({str(Path(row['a']).parent) for row in rows})
        operation_id = journal.get('id')
        if operation_id is None:
            digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
            operation_id = 'journal-' + digest
        values = (operation_id, journal.get('date', self.timestamp()), status, error,
                  journal.get('preset', ''), json.dumps(journal.get('rules', []), ensure_ascii=False),
                  json.dumps(folders, ensure_ascii=False), json.dumps(rows, ensure_ascii=False),
                  journal.get('original'), len(rows), len(rows) if status == '成功' else 0,
                  len(rows) if status in ('失敗', '復元済み', '要復元') else 0)
        with self.connection() as db:
            db.execute("""
                INSERT INTO operations (id, date, status, error, preset, rules, folders, rows, original,
                                        target_count, success_count, failure_count)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET status=excluded.status, error=excluded.error,
                  success_count=excluded.success_count, failure_count=excluded.failure_count
            """, values)
            if status == '成功' and journal.get('original'):
                db.execute('UPDATE operations SET restored=1 WHERE id=?', (journal['original'],))
            elif status == '成功' and journal.get('undo'):
                db.execute("UPDATE operations SET restored=1 WHERE id LIKE 'legacy-%'")

    @staticmethod
    def timestamp():
        return datetime.now().astimezone().isoformat(timespec='seconds')

    def run(self, pairs, undo=False, *, expected=None, preset='', rules=None, progress=None, cancelled=None):
        with self.lock():
            pairs = list(pairs)
            metadata = dict(id=uuid.uuid4().hex, date=self.timestamp(), preset=preset, rules=rules or [])
            try:
                if any(a.suffix != b.suffix for a, b in pairs):
                    raise ValueError('拡張子は変更できません')
                return self._run(pairs, undo, expected, metadata=metadata, progress=progress, cancelled=cancelled)
            except (OSError, ValueError) as exc:
                if not self.log.exists():
                    rows = [dict(a=str(a.absolute()), b=str(b.absolute()), identity=(expected or {}).get(str(a.absolute())))
                            for a, b in pairs if str(a) != str(b)]
                    if rows:
                        self.record(dict(metadata, rows=rows), '失敗', str(exc))
                raise

    def _started(self, journal):
        self.record(journal, '処理中')

    def _rolled_back(self, journal, error):
        self.record(journal, '復元済み', error)

    def _recovery_failed(self, journal, error):
        try:
            self.record(journal, '要復元', error)
        except (OSError, sqlite3.Error):
            # The on-disk journal remains authoritative if SQLite is unavailable.
            pass

    def _commit(self, journal):
        self.check_rows(journal['rows'])
        self.record(journal, '成功')
        self.log.unlink()

    def recover(self):
        with self.lock():
            try:
                return self._recover()
            except Exception as exc:
                if self.log.exists():
                    journal = self.read(self.log)
                    if isinstance(journal, list):
                        journal = dict(rows=journal)
                    self.record(journal, '要復元', str(exc))
                raise

    def operations(self, *, date='', filename='', folder='', preset='', status=''):
        with self.connection() as db:
            records = db.execute('SELECT * FROM operations WHERE deleted=0 ORDER BY sequence DESC').fetchall()
        for record in records:
            item = dict(record)
            for label in ('rules', 'folders', 'rows'):
                item[label] = json.loads(item[label])
            if (date in item['date'] and preset.casefold() in item['preset'].casefold()
                    and (not status or status == item['status'])
                    and any(folder.casefold() in path.casefold() for path in item['folders'])
                    and any(filename.casefold() in Path(row[k]).name.casefold()
                            for row in item['rows'] for k in ('a', 'b'))):
                yield item

    def latest(self):
        # A deleted last operation must not silently change what “undo” means.
        with self.connection() as db:
            row = db.execute("""
                SELECT id, deleted, restored FROM operations
                WHERE status='成功' AND original IS NULL ORDER BY sequence DESC LIMIT 1
            """).fetchone()
        return row['id'] if row and not (row['deleted'] or row['restored']) else None

    def restore_plan(self, operation_id):
        if self.log.exists():
            raise ValueError('先に中断した処理を復元してください')
        with self.connection() as db:
            row = db.execute('SELECT * FROM operations WHERE id=? AND deleted=0', (operation_id,)).fetchone()
            if not row or row['status'] != '成功' or row['restored']:
                raise ValueError('この処理は復元できません')
            rows = json.loads(row['rows'])
            if row['original']:
                raise ValueError('復元操作の履歴は再復元できません。必要な場合は新規の変更として実行してください')
            later = db.execute(
                "SELECT rows FROM operations WHERE sequence>? AND status='成功' AND original IS NULL AND restored=0",
                (row['sequence'],)).fetchall()
        self.check_rows(rows)
        paths = {key(entry[k]) for entry in rows for k in ('a', 'b')}
        ids = {tuple(entry['identity'][:2]) for entry in rows}
        for result in later:
            for entry in json.loads(result['rows']):
                if paths.intersection(key(entry[k]) for k in ('a', 'b')) or tuple(entry['identity'][:2]) in ids:
                    raise ValueError('後続の名前変更履歴と重複しています')
        pairs = [(Path(entry['b']), Path(entry['a'])) for entry in rows]
        expected = {entry['b']: entry['identity'] for entry in rows}
        validate(pairs)
        for current, _ in pairs:
            if identity(current) != expected[str(current)]:
                raise ValueError(f'ファイルの同一性を確認できません: {current}')
        return pairs, expected

    def restore(self, operation_id, *, progress=None, cancelled=None):
        with self.lock():
            pairs, expected = self.restore_plan(operation_id)
            self._run(pairs, True, expected, metadata=dict(id=uuid.uuid4().hex, date=self.timestamp(),
                      original=operation_id), progress=progress, cancelled=cancelled)

    def undo(self):
        operation_id = self.latest()
        if not operation_id:
            raise ValueError('取り消せる変更履歴がありません')
        self.restore(operation_id)

    def delete(self, operation_ids):
        with self.lock(), self.connection() as db:
            if self.log.exists():
                raise ValueError('中断した処理を復元するまで履歴を削除できません')
            for operation_id in operation_ids:
                row = db.execute('SELECT status FROM operations WHERE id=?', (operation_id,)).fetchone()
                if row and row['status'] in ('処理中', '要復元'):
                    raise ValueError('処理中または未復元の履歴は削除できません')
                # Preserve paths and file IDs as evidence for dependency checks.
                db.execute("UPDATE operations SET deleted=1, preset='', rules='[]', error='' WHERE id=?", (operation_id,))
