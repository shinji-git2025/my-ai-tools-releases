from datetime import datetime
import json
import os
from pathlib import Path
import tempfile


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write_json(path, data, *, replace=True):
    path = Path(path)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            handle.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        if replace:
            os.replace(temporary, path)
        else:
            from engine import move
            move(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def validate_settings(settings):
    if not isinstance(settings, dict) or set(settings) != {'rules', 'scan', 'sort', 'reverse', 'filter', 'config'}:
        raise ValueError('設定形式が不正です')
    if (type(settings['sort']) is not int or not 0 <= settings['sort'] <= 4
            or type(settings['reverse']) is not bool or not isinstance(settings['filter'], str)
            or not isinstance(settings['rules'], list) or not isinstance(settings['config'], dict)):
        raise ValueError('設定値が不正です')
    scan = settings['scan']
    if (not isinstance(scan, dict) or set(scan) != {'recursive', 'depth', 'excluded', 'hidden_files', 'hidden_folders'}
            or any(type(scan[k]) is not bool for k in ('recursive', 'hidden_files', 'hidden_folders'))
            or (scan['depth'] is not None and (type(scan['depth']) is not int or scan['depth'] < 0))
            or not isinstance(scan['excluded'], list) or any(not isinstance(v, str) for v in scan['excluded'])):
        raise ValueError('フォルダー設定が不正です')
    allowed = {'mode', 'a', 'b', 'case', 'number', 'start', 'step', 'digits', 'sep', 'front', 'keep',
               'number_text', 'per_folder', 'date', 'datekind', 'custom', 'format', 'datesep', 'datefront', 'enabled'}
    config_keys = (allowed - {'enabled'}) | {'number_base'}
    for rule, keys in [(settings['config'], config_keys), *((rule, allowed) for rule in settings['rules'])]:
        if not isinstance(rule, dict) or set(rule) - keys:
            raise ValueError('ルールの形式が不正です')
        for field, value in rule.items():
            if field in {'case', 'number', 'front', 'keep', 'per_folder', 'date', 'datefront', 'enabled'}:
                valid = type(value) is bool
            elif field in {'start', 'step', 'digits'}:
                valid = type(value) is int and 0 <= value <= 999999999
                if field == 'digits':
                    valid = valid and 1 <= value <= 12
                if field == 'step':
                    valid = valid and 1 <= value <= 999999
            else:
                valid = isinstance(value, str) or (field == 'number_text' and value is None)
            if not valid:
                raise ValueError(f'無効なルール設定: {field}')
        if rule.get('mode', 'なし') not in {'なし', '置換', '削除', '先頭追加', '末尾追加', '全面変更',
                                              '先頭削除', '末尾削除', '位置挿入'}:
            raise ValueError('文字列操作が不正です')
        if rule.get('number') and not {'start', 'step', 'digits', 'sep', 'front', 'keep'} <= set(rule):
            raise ValueError('連番の設定が不足しています')
        if rule.get('date'):
            if not {'datekind', 'custom', 'format', 'datesep', 'datefront'} <= set(rule):
                raise ValueError('日付の設定が不足しています')
            if rule['datekind'] not in {'現在日', '作成日', '更新日', '任意'}:
                raise ValueError('日付の種類が不正です')
            if rule['format'] not in {'%Y%m%d', '%Y-%m-%d', '%Y_%m_%d', '%y%m%d', '%Y年%m月%d日'}:
                raise ValueError('日付形式が不正です')
            if rule['datekind'] == '任意':
                datetime.fromisoformat(rule['custom'])


class Presets:
    def __init__(self, folder, lock):
        self.path = Path(folder) / 'presets.json'
        self.lock = lock

    @staticmethod
    def decode(data):
        if not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('presets'), list):
            raise ValueError('プリセットの形式が不正です')
        entries = {}
        for item in data['presets']:
            if (not isinstance(item, dict) or set(item) != {'name', 'description', 'settings', 'created', 'updated', 'favorite'}
                    or any(not isinstance(item[k], str) for k in ('name', 'description', 'created', 'updated'))
                    or not item['name'].strip() or item['name'] in entries or type(item['favorite']) is not bool):
                raise ValueError('プリセットの項目が不正または重複しています')
            for field in ('created', 'updated'):
                datetime.fromisoformat(item[field])
            validate_settings(item['settings'])
            entries[item['name']] = item
        return entries

    def list(self):
        return self.decode(read_json(self.path)) if self.path.exists() else {}

    @staticmethod
    def write(path, items, *, replace=True):
        data = {'version': 1, 'presets': list(items.values())}
        Presets.decode(data)
        write_json(path, data, replace=replace)

    def save(self, name, description, settings, *, old=None, favorite=None):
        name = name.strip()
        timestamp = datetime.now().astimezone().isoformat(timespec='seconds')
        with self.lock():
            entries = self.list()
            if name in entries and name != old:
                raise ValueError('同じ名前のプリセットがあります')
            previous = entries.pop(old) if old is not None else {}
            entries[name] = dict(name=name, description=description, settings=settings,
                                 created=previous.get('created', timestamp), updated=timestamp,
                                 favorite=previous.get('favorite', False) if favorite is None else favorite)
            self.write(self.path, entries)

    def delete(self, name):
        with self.lock():
            entries = self.list()
            del entries[name]
            self.write(self.path, entries)

    def import_file(self, path):
        imported = self.decode(read_json(path))
        with self.lock():
            entries = self.list()
            if entries.keys() & imported.keys():
                raise ValueError('同じ名前のプリセットがあります')
            self.write(self.path, entries | imported)
