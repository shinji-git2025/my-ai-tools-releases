from datetime import datetime
from pathlib import Path
import json
import os

import pytest
from openpyxl import Workbook, load_workbook

from engine import Engine, identity, move
from file_scanner import scan
from history_manager import HistoryEngine
from mapping_table import COLUMNS, ENCODINGS, export, mapping, rows_from, sheets
from preset_manager import Presets
from rule_engine import RuleEngine


def dummy(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('テスト', encoding='utf-8')
    return path


def test_order_repeated_disabled_and_current_date():
    path = Path('コピー_scan001.pdf')
    chain = [
        dict(mode='削除', a='コピー_'),
        dict(mode='置換', a='scan', b='報告書'),
        dict(mode='置換', a='報告書', b='資料'),
        dict(mode='全面変更', a='無効', enabled=False),
        dict(date=True, datekind='現在日', format='%Y%m%d', datesep='_', datefront=True),
    ]
    assert RuleEngine(chain, datetime(2026, 11, 30)).name(path) == '20261130_資料001.pdf'
    chain[1], chain[2] = chain[2], chain[1]
    assert RuleEngine(chain, datetime(2026, 12, 1)).name(path) == '20261201_報告書001.pdf'
    assert RuleEngine([dict(mode='全面変更', a=''), dict(mode='末尾追加', a='再入力')]).name(path) == '再入力.pdf'


@pytest.mark.parametrize('local,expected', [(False, '03'), (True, '02')])
def test_numbering_scopes(tmp_path, local, expected):
    paths = [tmp_path / '前/a.txt', tmp_path / '後/a.txt', tmp_path / '前/b.txt']
    rules = [dict(number=True, start=1, step=1, digits=2, sep='_', front=False, keep=True, per_folder=local)]
    assert [RuleEngine(rules).name(paths[0])] == ['a_01.txt']
    engine = RuleEngine(rules)
    assert [engine.name(p) for p in paths][-1] == f'b_{expected}.txt'


def test_presets_round_trip_operations_and_corruption(tmp_path):
    profile = Engine(tmp_path / 'profile')
    store = Presets(profile.folder, profile.lock)
    settings = dict(rules=[dict(mode='先頭追加', a='確認_', enabled=True)], config={}, sort=1, reverse=True,
                    filter='pdf', scan=dict(recursive=True, depth=2, excluded=['除外'],
                                            hidden_files=False, hidden_folders=False))
    store.save('報告書', '説明', settings)
    reboot = Presets(profile.folder, profile.lock)
    assert reboot.list()['報告書']['settings'] == settings
    reboot.save('報告書', '追記', settings, old='報告書', favorite=True)
    reboot.save('資料', '追記', settings, old='報告書')
    reboot.save('コピー', '', settings)
    assert reboot.list()['資料']['favorite']
    exported = tmp_path / 'presets.json'
    store.write(exported, reboot.list())
    reboot.delete('資料')
    reboot.delete('コピー')
    reboot.import_file(exported)
    assert set(reboot.list()) == {'資料', 'コピー'}
    with pytest.raises(ValueError):
        reboot.import_file(exported)
    assert all('files' not in entry for entry in reboot.list().values())
    reboot.path.write_text('{', encoding='utf-8')
    with pytest.raises(ValueError):
        reboot.save('破損', '', settings)
    assert reboot.path.read_text() == '{'


def test_scanner_depth_filters_duplicate_and_links(tmp_path):
    root = tmp_path / 'root'
    names = ['同名.pdf', '下/同名.pdf', '下/奥/資料.PDF', '除外/対象外.pdf',
             '無効.txt', '.隠し.pdf', '.隠し/資料.pdf']
    for filename in names:
        dummy(root / filename)
    outside = dummy(tmp_path / 'outside/対象外.pdf')
    if os.name != 'nt':
        (root / 'リンク').symlink_to(outside.parent, target_is_directory=True)
        os.link(root / '同名.pdf', root / '下/別名.pdf')
    files, errors = scan(root, recursive=True, extensions='.PDF', excluded=['除外'])
    assert not errors
    assert {p.relative_to(root).as_posix() for p in files} == set(names[:3])
    assert len(scan(root, recursive=True, extensions='pdf', excluded=['除外'], depth=1)[0]) == 2
    assert len(scan(root, extensions='pdf')[0]) == 1
    assert len(scan(root, recursive=True, hidden_files=True, hidden_folders=True, extensions='pdf')[0]) == 6


def test_scan_reports_inaccessible_directory(tmp_path, monkeypatch):
    import file_scanner
    blocked = dummy(tmp_path / '拒否/a.txt').parent
    saved = file_scanner.os.scandir

    def scandir(path):
        if path == blocked:
            raise PermissionError('拒否')
        return saved(path)

    monkeypatch.setattr(file_scanner.os, 'scandir', scandir)
    files, errors = scan(tmp_path, recursive=True)
    assert files == [] and str(blocked) in errors[0]


@pytest.mark.parametrize('encoding', ENCODINGS)
def test_csv_japanese_and_formula_protection(tmp_path, encoding):
    path = tmp_path / '入力.csv'
    export(path, COLUMNS, [('日本語', '変更前.pdf', '変更後.pdf', True, '=1+1')], encoding=encoding)
    data = rows_from(path, encoding=encoding)
    assert data[0] == list(COLUMNS)
    assert data[1] == ['日本語', '変更前.pdf', '変更後.pdf', 'True', "'=1+1"]
    assert path.read_bytes().startswith(b'\xef\xbb\xbf') == (encoding == 'utf-8-sig')
    with pytest.raises(FileExistsError):
        export(path, COLUMNS, [])


def test_excel_sheet_formula_detection_and_literal_export(tmp_path):
    path = tmp_path / '表.xlsx'
    workbook = Workbook()
    workbook.create_sheet('対象').append(COLUMNS)
    workbook['対象'].append(['', '前.txt', '=1+1', '対象', None])
    workbook.save(path)
    dummy(tmp_path / '前.txt')
    assert sheets(path) == ['Sheet', '対象']
    rows = rows_from(path, sheet='対象')
    assert '数式' in mapping(tmp_path, rows[1:], range(5))[2][2]
    output = tmp_path / '出力.xlsx'
    export(output, COLUMNS, [('', '前.txt', '=1+1', True, '-2+3')])
    book = load_workbook(output)
    assert book.active['C2'].data_type == book.active['E2'].data_type == 's'
    assert book.active['C2'].value == '=1+1'
    book.close()


@pytest.mark.parametrize('suffix', ['.csv', '.xlsx'])
def test_mapping_ambiguity_duplicate_missing_outside_target_conflict(tmp_path, suffix):
    root = tmp_path / 'root'
    a = dummy(root / '下/a.pdf')
    dummy(root / '別/a.pdf')
    b = dummy(root / '下/b.pdf')
    dummy(tmp_path / '外/outside.pdf')
    path = tmp_path / ('sheet' + suffix)
    export(path, COLUMNS, [
        ('', '', '', '', ''),
        ('', a.name, 'z.pdf', True, ''),
        ('下/a.pdf', a.name, 'z.pdf', True, ''),
        ('下', a.name, 'q.pdf', True, ''),
        ('下', b.name, 'z.pdf', True, ''),
        ('', '存在しない.pdf', 'z.pdf', True, ''),
        ('../外', 'outside.pdf', 'z.pdf', True, ''),
        (str(tmp_path / '外'), 'outside.pdf', 'z.pdf', True, ''),
        ('下', 'new.pdf', 'z.pdf', True, ''),
        ('別', a.name, 'bad?.pdf', True, ''),
        ('別', a.name, '異なる拡張子.txt', True, ''),
    ])
    pairs, _, errors = mapping(root, rows_from(path)[1:], range(5))
    assert pairs == [(a, a.with_name('z.pdf')), (b, b.with_name('z.pdf'))]
    assert '一意' in errors[3]
    assert '重複' in errors[5] and '重複' in errors[4] and '重複' in errors[6]
    assert '存在しません' in errors[7] and '存在しません' in errors[10]
    assert '対象フォルダー外' in errors[8] and '対象フォルダー外' in errors[9]
    assert '禁止文字' in errors[11] and '拡張子' in errors[12]
    assert 2 not in errors


def test_mapping_refuses_symlink_path_and_preserves_extension(tmp_path):
    if os.name == 'nt':
        pytest.skip('リンク作成に特権が必要な場合がある')
    root = tmp_path / 'root'
    file = dummy(root / '内/前.PDF')
    outside = dummy(tmp_path / '外/前.PDF')
    (root / 'link').symlink_to(outside.parent, target_is_directory=True)
    pairs, skipped, errors = mapping(root, [('link', '前.PDF', '後.pdf', '対象', ''),
                                           ('内', '前.PDF', '後.pdf', '対象', '')], range(5))
    assert 'リンク' in errors[2]
    assert pairs == [(file, file.with_name('後.PDF'))] and not skipped


def test_history_migration_search_and_independent_restore(tmp_path):
    profile = tmp_path / 'profile'
    old = Engine(profile)
    a = dummy(tmp_path / '文書/旧.txt')
    b = a.with_name('移行.txt')
    old.run([(a, b)])
    history = HistoryEngine(profile)
    assert (profile / 'history.json.bak').is_file() and not old.history.exists()
    record, = history.operations(filename='旧', folder='文書', status='成功')
    c = dummy(tmp_path / '他/別.txt')
    d = c.with_name('最新.txt')
    history.run([(c, d)], preset='お気に入り', rules=[{'mode': '全面変更'}])
    history = HistoryEngine(profile)
    found, = history.operations(preset='お気に入り', date=datetime.now().date().isoformat())
    assert found['rules'] == [{'mode': '全面変更'}]
    history.restore(record['id'])
    assert a.read_text(encoding='utf-8') == 'テスト' and d.is_file() and not b.exists()
    assert any(entry['original'] == record['id'] for entry in history.operations())
    assert next(entry for entry in history.operations() if entry['id'] == record['id'])['restored']


def test_history_dependency_collision_and_deletion(tmp_path):
    app = HistoryEngine(tmp_path / 'profile')
    a = dummy(tmp_path / 'a.txt')
    b, c = a.with_name('b.txt'), a.with_name('c.txt')
    app.run([(a, b)])
    first, = app.operations()
    app.run([(b, c)])
    last, _ = app.operations()
    with pytest.raises(ValueError, match='後続'):
        app.restore(first['id'])
    app.restore(last['id'])
    dummy(a)
    with pytest.raises(ValueError, match='衝突'):
        app.restore(first['id'])
    a.unlink()
    app.restore(first['id'])
    assert a.exists() and not b.exists() and not c.exists()
    app.delete([first['id']])
    assert first['id'] not in [row['id'] for row in app.operations()]


def test_abnormal_exit_recovery_and_delete_protection(tmp_path, monkeypatch):
    app = HistoryEngine(tmp_path / 'profile')
    src = dummy(tmp_path / 'original.txt')
    dest = src.with_name('renamed.txt')

    def interrupted(done, total):
        if done == 1:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        app.run([(src, dest)], progress=interrupted)
    reopened = HistoryEngine(app.folder)
    operation, = reopened.operations(status='処理中')
    with pytest.raises(ValueError):
        reopened.delete([operation['id']])
    assert not src.exists() and reopened.log.exists()
    assert reopened.recover() and src.exists() and not dest.exists()
    final, = reopened.operations(status='復元済み')
    assert final['id'] == operation['id']


def test_cancellation_rolls_back_large_batch(tmp_path):
    app = HistoryEngine(tmp_path / 'profile')
    paths = [dummy(tmp_path / f'a{i}.txt') for i in range(1001)]
    pairs = [(path, path.with_name('後' + path.name)) for path in paths]
    cancelled = False

    def progress(done, total):
        nonlocal cancelled
        assert total == 2002
        cancelled = done == 1200

    with pytest.raises(RuntimeError, match='中止'):
        app.run(pairs, progress=progress, cancelled=lambda: cancelled)
    assert all(a.is_file() and not b.exists() for a, b in pairs)
    app.run(pairs)
    assert all(not a.exists() and b.is_file() for a, b in pairs)
    record, = app.operations(status='成功')
    assert len(record['rows']) == 1001
    app.undo()
    assert all(a.is_file() and not b.exists() for a, b in pairs)


def test_revalidation_failure_is_saved(tmp_path):
    app = HistoryEngine(tmp_path / 'profile')
    src = dummy(tmp_path / 'a.txt')
    occupied = dummy(tmp_path / 'b.txt')
    with pytest.raises(ValueError, match='衝突'):
        app.run([(src, occupied)], expected={str(src): identity(src)})
    failed, = app.operations(status='失敗')
    assert failed['target_count'] == failed['failure_count'] == 1
    assert failed['success_count'] == 0 and '衝突' in failed['error']
    assert src.exists() and occupied.exists()


def test_real_process_exit_and_profile_lock(tmp_path):
    import subprocess
    import sys

    app = HistoryEngine(tmp_path / 'profile')
    src = dummy(tmp_path / 'a.txt')
    dest = src.with_name('b.txt')
    code = """
import os, sys
from pathlib import Path
from history_manager import HistoryEngine
def interrupted(done, total):
    if done == 2:
        os._exit(77)
HistoryEngine(sys.argv[1]).run([(Path(sys.argv[2]), Path(sys.argv[3]))], progress=interrupted)
"""
    arguments = [sys.executable, '-c', code, str(app.folder), str(src), str(dest)]
    with app.lock():
        assert subprocess.run(arguments, capture_output=True, check=False).returncode != 77
    assert subprocess.run(arguments, check=False).returncode == 77
    assert dest.exists() and app.log.exists()
    assert HistoryEngine(app.folder).recover()
    assert src.exists() and not dest.exists() and not app.log.exists()


def test_gui_modes_and_preset_round_trip(tmp_path, monkeypatch):
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    from main import Window

    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'profile'))
    window = Window()
    a, b = dummy(tmp_path / 'a.pdf'), dummy(tmp_path / 'b.pdf')
    window.add([a, b])
    window.rules = [dict(mode='先頭追加', a='確認_'), dict(mode='末尾追加', a='_済')]
    window.preview()
    assert window.table.item(0, 2).text() == '確認_a_済.pdf'
    window.presets.save('確認', '', window.settings())
    window.rules.clear()
    window.load_settings(window.presets.list()['確認']['settings'])
    window.preview()
    assert window.table.item(0, 2).text() == '確認_a_済.pdf'
    assert a.is_file() and b.is_file()
    window.mapping_data = ({a: a.with_name('指定.pdf')}, [b], {3: '重複'}, tmp_path)
    window.preview()
    assert window.table.item(0, 2).text() == '指定.pdf'
    assert window.table.item(1, 5).text() == '対象外'
    assert not window.go.isEnabled()
    window.normal_mode()
    assert window.table.item(0, 2).text() == '確認_a_済.pdf'
    assert window.go.isEnabled()
    window.close()
    app.processEvents()
