import os
from pathlib import Path
import subprocess
import sys

import pytest

import engine
from engine import Engine, name_for, natural, validate, validation_errors


def file(folder, name, contents='sample'):
    path = folder / name
    path.write_text(contents, encoding='utf8')
    return path


def numbering(**kwargs):
    return dict(number=True, start=1, step=1, digits=3, sep='_',
                front=False, keep=True) | kwargs


@pytest.mark.parametrize(('config', 'expected'), [
    (dict(mode='置換', a='SCAN', b='資料'), '資料01.pdf'),
    (dict(mode='置換', a='SCAN', b='資料', case=True), 'scan01.pdf'),
    (dict(mode='削除', a='SCAN'), '01.pdf'),
    (dict(mode='先頭削除', a='4'), '01.pdf'),
    (dict(mode='末尾削除', a='2'), 'scan.pdf'),
    (dict(mode='先頭追加', a='済_'), '済_scan01.pdf'),
    (dict(mode='末尾追加', a='_済'), 'scan01_済.pdf'),
    (dict(mode='位置挿入', a='-', b='4'), 'scan-01.pdf'),
    (numbering(), 'scan01_001.pdf'),
    (numbering(start=98, step=7, digits=2, keep=False), '98.pdf'),
    (dict(mode='全面変更', a='資料'), '資料.pdf'),
], ids=['01-replace', '01-case', '02-remove', '02-first', '02-last',
        '03-prefix', '03-suffix', '03-insert', '04-number', '05-settings', '11-extension'])
def test_rules(config, expected):
    assert name_for(Path('scan01.pdf'), 0, config) == expected


def test_05_number_overflow():
    assert name_for(Path('scan.pdf'), 1, numbering(start=98, step=7, digits=2, front=True)) == '105_scan.pdf'


@pytest.mark.parametrize(('format_string', 'expected'), [
    ('%Y%m%d', '20261129'), ('%Y-%m-%d', '2026-11-29'), ('%Y_%m_%d', '2026_11_29'),
    ('%y%m%d', '261129'), ('%Y年%m月%d日', '2026年11月29日'),
])
def test_06_date(format_string, expected):
    config = dict(date=True, datekind='任意', custom='2026-11-29', format=format_string,
                  datefront=True, datesep='_')
    assert name_for(Path('scan.pdf'), 0, config) == expected + '_scan.pdf'


def test_07_natural_sort():
    assert sorted(['f10.pdf', 'f2.pdf', 'F1.pdf'], key=natural) == ['F1.pdf', 'f2.pdf', 'f10.pdf']


def test_08_duplicates(tmp_path):
    a = file(tmp_path, 'a')
    b = file(tmp_path, 'b')
    assert set(validation_errors([(a, tmp_path / 'C'), (b, tmp_path / 'c')])) == {0, 1}
    other = tmp_path / 'other'
    other.mkdir()
    validate([(a, a.with_name('c')), (file(other, 'a'), other / 'c')])


@pytest.mark.parametrize('name', ['LPT¹.txt', 'a?.pdf', 'a ', 'a.', 'x\x1f', 'a' * 256])
def test_09_invalid_names(tmp_path, name):
    a = file(tmp_path, 'a')
    with pytest.raises(ValueError):
        validate([(a, tmp_path / name)])


def test_10_overwrite_prevention(tmp_path):
    a = file(tmp_path, 'a', 'A')
    b = file(tmp_path, 'b', 'B')
    with pytest.raises(ValueError, match='衝突'):
        Engine(tmp_path / 'state').run([(a, b)])
    with pytest.raises(OSError):
        engine.move(a, b)
    assert a.read_text() == 'A' and b.read_text() == 'B'


def test_12_japanese(tmp_path):
    folder = tmp_path / '共有資料'
    folder.mkdir()
    before = file(folder, '以前の名前.txt', '内容')
    after = before.with_name('変更後.txt')
    Engine(tmp_path / 'state').run([(before, after)])
    assert not before.exists() and after.read_text(encoding='utf8') == '内容'


def test_13_multiple_rules():
    config = numbering(mode='全面変更', a='報告書', date=True, datekind='任意',
                       custom='2026-11-29', format='%Y%m%d', datefront=True, datesep='_')
    assert name_for(Path('scan.pdf'), 0, config) == '20261129_報告書_001.pdf'


def test_14_swap(tmp_path):
    a, b = file(tmp_path, 'a', 'A'), file(tmp_path, 'b', 'B')
    Engine(tmp_path / 'state').run([(a, b), (b, a)])
    assert a.read_text() == 'B' and b.read_text() == 'A'


def test_15_undo(tmp_path):
    a, b = file(tmp_path, 'a'), tmp_path / 'b'
    app = Engine(tmp_path / 'state')
    app.run([(a, b)])
    app.undo()
    assert a.read_text() == 'sample' and not b.exists() and not app.history.exists()


def test_16_rollback(tmp_path, monkeypatch):
    a, b = file(tmp_path, 'a', 'A'), file(tmp_path, 'b', 'B')
    app = Engine(tmp_path / 'state')
    move = engine.move
    attempts = []

    def fail_once(source, target):
        attempts.append(target)
        if len(attempts) == 4:
            raise PermissionError('injected failure')
        move(source, target)

    monkeypatch.setattr(engine, 'move', fail_once)
    with pytest.raises(RuntimeError, match='復元しました'):
        app.run([(a, b), (b, a)])
    assert a.read_text() == 'A' and b.read_text() == 'B' and not app.log.exists()


def test_17_case_only(tmp_path):
    a, b = file(tmp_path, 'sample.txt'), tmp_path / 'Sample.txt'
    Engine(tmp_path / 'state').run([(a, b)])
    assert {p.name for p in tmp_path.iterdir() if p.is_file()} == {b.name}
    assert b.read_text() == 'sample'


def test_18_history_across_processes(tmp_path):
    a, b = file(tmp_path, 'a'), tmp_path / 'b'
    folder = tmp_path / 'state'
    Engine(folder).run([(a, b)])
    subprocess.run([sys.executable, '-c', 'import sys; from engine import Engine; Engine(sys.argv[1]).undo()',
                    str(folder)], check=True)
    assert a.read_text() == 'sample' and not b.exists()


def test_20_thousand_files(tmp_path):
    app = Engine(tmp_path / 'state')
    pairs = []
    for i in range(1000):
        before = file(tmp_path, f'資料{i}.txt', str(i))
        after = before.with_name(name_for(before, i, numbering(keep=False)))
        pairs.append((before, after))
    app.run(pairs)
    assert len(list(tmp_path.glob('*.txt'))) == 1000
    assert all(not before.exists() and after.read_text() == str(i)
               for i, (before, after) in enumerate(pairs))
    app.undo()
    assert len(list(tmp_path.glob('*.txt'))) == 1000
    assert all(before.read_text() == str(i) and not after.exists()
               for i, (before, after) in enumerate(pairs))
    assert not app.log.exists() and not app.history.exists()


@pytest.mark.parametrize('stop_after', [1, 3, 4])
def test_process_exit_and_recovery(tmp_path, stop_after):
    a, b = file(tmp_path, 'a', 'A'), file(tmp_path, 'b', 'B')
    script = """
import os
import sys
from pathlib import Path
import engine
folder = Path(sys.argv[1])
stop_after = int(sys.argv[2])
move = engine.move
calls = []
def quit_after_move(a, b):
    move(a, b)
    calls.append(b)
    if len(calls) == stop_after:
        os._exit(31)
engine.move = quit_after_move
a, b = folder / 'a', folder / 'b'
engine.Engine(folder / 'state').run([(a, b), (b, a)])
"""
    result = subprocess.run([sys.executable, '-c', script, str(tmp_path), str(stop_after)])
    assert result.returncode == 31
    app = Engine(tmp_path / 'state')
    assert app.recover() and not app.recover()
    assert a.read_text() == 'A' and b.read_text() == 'B'
    assert not list(tmp_path.glob('.r*'))


def test_recovery_retry_after_conflict(tmp_path, monkeypatch):
    a, b = file(tmp_path, 'a', 'A'), tmp_path / 'b'
    app = Engine(tmp_path / 'state')
    real_move = engine.move

    def interrupt(source, target):
        real_move(source, target)
        raise KeyboardInterrupt()

    monkeypatch.setattr(engine, 'move', interrupt)
    with pytest.raises(KeyboardInterrupt):
        app.run([(a, b)])
    monkeypatch.setattr(engine, 'move', real_move)
    a.write_text('external')
    with pytest.raises(FileExistsError):
        app.recover()
    assert a.read_text() == 'external' and app.log.exists()
    a.unlink()
    assert app.recover() and a.read_text() == 'A'


def test_commit_retry(tmp_path, monkeypatch):
    a, b = file(tmp_path, 'a', 'A'), tmp_path / 'b'
    app = Engine(tmp_path / 'state')
    save = app.save

    def fail_history(path, data):
        if path == app.history:
            raise OSError('history write failure')
        save(path, data)

    monkeypatch.setattr(app, 'save', fail_history)
    with pytest.raises(OSError):
        app.run([(a, b)])
    restarted = Engine(app.folder)
    assert restarted.recover() and b.read_text() == 'A'
    restarted.undo()
    assert a.read_text() == 'A'


def test_permission_preflight(tmp_path, monkeypatch):
    a, b = file(tmp_path, 'a'), tmp_path / 'b'

    def deny(path, directory=False):
        if path == a:
            raise PermissionError('denied')

    monkeypatch.setattr(engine, 'check_access', deny)
    assert 'アクセスが拒否' in validation_errors([(a, b)])[0]
    with pytest.raises(ValueError, match='denied'):
        Engine(tmp_path / 'state').run([(a, b)])
    assert a.exists() and not b.exists()


def test_legacy_journal(tmp_path):
    a, b, t = file(tmp_path, 'a'), tmp_path / 'b', tmp_path / '.rename-legacy'
    app = Engine(tmp_path / 'state')
    app.save(app.log, [dict(a=str(a), b=str(b), t=str(t), current=str(a), identity=engine.identity(a))])
    engine.move(a, t)
    assert app.recover() and a.read_text() == 'sample'


def test_undo_rejects_modified_file(tmp_path):
    a, b = file(tmp_path, 'a'), tmp_path / 'b'
    app = Engine(tmp_path / 'state')
    app.run([(a, b)])
    b.write_text('externally edited')
    with pytest.raises(ValueError, match='同一性'):
        app.undo()
    assert not a.exists() and b.read_text() == 'externally edited' and app.history.exists()


def test_case_only_crash_recovery(tmp_path, monkeypatch):
    a, b = file(tmp_path, 'sample.txt'), tmp_path / 'Sample.txt'
    app = Engine(tmp_path / 'state')
    real_move = engine.move

    def interrupt(source, target):
        real_move(source, target)
        if target.name == b.name:
            raise KeyboardInterrupt()

    monkeypatch.setattr(engine, 'move', interrupt)
    with pytest.raises(KeyboardInterrupt):
        app.run([(a, b)])
    monkeypatch.setattr(engine, 'move', real_move)
    assert app.recover()
    assert {p.name for p in tmp_path.iterdir() if p.is_file()} == {a.name}


def test_legacy_history(tmp_path):
    a, b = tmp_path / 'a', file(tmp_path, 'b')
    app = Engine(tmp_path / 'state')
    app.save(app.history, [dict(a=str(a), b=str(b), current=str(b), identity=engine.identity(b))])
    app.undo()
    assert a.read_text() == 'sample'


def test_06_file_dates(tmp_path):
    from datetime import datetime

    a = file(tmp_path, 'a.txt')
    timestamp = datetime(2020, 1, 5, 12).timestamp()
    os.utime(a, (timestamp, timestamp))
    options = dict(date=True, format='%Y%m%d', datefront=False, datesep='_')
    assert name_for(a, 0, options | dict(datekind='更新日')) == 'a_20200105.txt'
    st = a.stat()
    created = datetime.fromtimestamp(getattr(st, 'st_birthtime', st.st_ctime)).strftime('%Y%m%d')
    assert name_for(a, 0, options | dict(datekind='作成日')) == f'a_{created}.txt'


def test_temporary_path_limit_is_reported_before_rename(tmp_path):
    # Keep the target shorter than 260 UTF-16 units while leaving insufficient
    # room for the temporary name, including its directory separator.
    length = 240 - len(str(tmp_path)) - 1
    directory = tmp_path / ('x' * length)
    directory.mkdir()
    source = file(directory, 'a')
    target = directory / 'b'
    pairs = [(source, target)]
    app = Engine(tmp_path / 'state')
    assert '仮名' in validation_errors(pairs)[0]
    with pytest.raises(ValueError, match='仮名'):
        app.run(pairs)
    assert source.exists() and not target.exists() and not app.log.exists()


def test_recovery_can_resume_after_second_interruption(tmp_path, monkeypatch):
    a, b = file(tmp_path, 'a', 'A'), file(tmp_path, 'b', 'B')
    app = Engine(tmp_path / 'state')
    real_move = engine.move

    def interrupt_on_final_move(source, target):
        real_move(source, target)
        if target == a:
            raise KeyboardInterrupt()

    monkeypatch.setattr(engine, 'move', interrupt_on_final_move)
    with pytest.raises(KeyboardInterrupt):
        app.run([(a, b), (b, a)])

    def interrupt_on_first_restore(source, target):
        real_move(source, target)
        if target == a:
            raise KeyboardInterrupt()

    monkeypatch.setattr(engine, 'move', interrupt_on_first_restore)
    with pytest.raises(KeyboardInterrupt):
        Engine(app.folder).recover()

    monkeypatch.setattr(engine, 'move', real_move)
    assert Engine(app.folder).recover()
    assert a.read_text() == 'A' and b.read_text() == 'B' and not app.log.exists()
