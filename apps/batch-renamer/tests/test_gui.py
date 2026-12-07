import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QApplication

from main import Window, difference


@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'profile'))
    widget = Window()
    widget.show()
    app.processEvents()
    yield widget
    widget.close()


def test_19_number_excludes_unchecked_rows(window, tmp_path):
    paths = [tmp_path / name for name in ('a.pdf', 'b.pdf', 'c.pdf')]
    for path in paths:
        path.touch()
    window.add(paths)
    window.fields['number'].setChecked(True)
    window.table.item(1, 0).setCheckState(Qt.Unchecked)
    assert window.table.item(1, 5).text() == '対象外'
    assert window.table.item(2, 2).text() == 'c_002.pdf'
    assert len(window.pairs) == 2


def test_drag_restore_and_external_drop(window, tmp_path):
    paths = [tmp_path / name for name in ('f10.txt', 'f2.txt', 'a.txt')]
    for path in paths:
        path.touch()
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    external = QDropEvent(QPointF(0, 1), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    window.table.dropEvent(external)
    assert external.isAccepted() and window.paths == paths
    window.fields['number'].setChecked(True)

    internal = QMimeData()
    internal.setData(window.table.mime_type, b'0')

    class RowDrop(QDropEvent):
        def source(self):
            return window.table

    y = window.table.rowViewportPosition(2) + window.table.rowHeight(2) - 1
    drop = RowDrop(QPointF(0, y), Qt.MoveAction, internal, Qt.LeftButton, Qt.NoModifier)
    window.table.dropEvent(drop)
    assert drop.isAccepted() and window.paths == paths[1:] + paths[:1]
    assert window.table.item(0, 2).text() == 'f2_001.txt'
    window.restore_order()
    assert window.paths == paths
    window.reorder(True)
    assert window.paths == paths[::-1]


def test_diff_and_errors(window, tmp_path):
    old, new = difference('日本A&.pdf', '日本B&.pdf')
    assert '>A</span>&amp;.pdf' in old
    assert '>B</span>&amp;.pdf' in new
    paths = [tmp_path / name for name in ('a.pdf', 'b.pdf')]
    for path in paths:
        path.touch()
    window.add(paths)
    window.fields['a'].setText('既存<')
    window.fields['mode'].setCurrentText('全面変更')
    assert len(window.errors) == 2 and not window.go.isEnabled()
    assert '禁止文字' in window.table.item(0, 5).toolTip()
    window.fields['a'].setText('別名')
    assert '重複' in window.table.item(0, 5).toolTip()
    window.fields['number'].setChecked(True)
    assert window.go.isEnabled() and not window.errors
    assert 'background:' in window.table.item(0, 2).data(Qt.UserRole)


def test_execute_undo_and_recover_from_window(window, app, tmp_path, monkeypatch):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, 'question', lambda *args: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, 'information', lambda *args: None)

    def wait():
        for _ in range(200):
            app.processEvents()
            if window.worker is None:
                return
            QTest.qWait(10)
        pytest.fail('処理完了を待機中にタイムアウト')

    path = tmp_path / '資料.txt'
    path.write_text('payload')
    window.add([path])
    window.fields['number'].setChecked(True)
    window.execute()
    wait()
    renamed = path.with_name('資料_001.txt')
    assert renamed.read_text() == 'payload' and not path.exists() and window.undo_button.isEnabled()
    window.undo()
    wait()
    assert path.read_text() == 'payload' and not renamed.exists()

    from engine import identity, move
    temporary = path.with_name('.r-interrupted')
    row = dict(a=str(path), b=str(renamed), t=str(temporary), identity=identity(path))
    window.engine.save(window.engine.log, dict(phase='rename', undo=False, rows=[row]))
    move(path, temporary)
    window.preview()
    assert window.recover_button.isVisible() and not window.go.isEnabled()
    window.recover()
    wait()
    assert path.read_text() == 'payload' and not window.recover_button.isVisible()


def test_execute_rejects_replaced_source_after_preview(window, app, tmp_path, monkeypatch):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox

    source = tmp_path / 'original.txt'
    source.write_text('original')
    replacement = tmp_path / 'replacement.txt'
    replacement.write_text('different')
    window.add([source])
    window.fields['number'].setChecked(True)
    messages = []

    def confirm(*args):
        replacement.replace(source)
        return QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, 'question', confirm)
    monkeypatch.setattr(window, 'message', lambda title, detail: messages.append(detail))
    window.execute()

    for _ in range(200):
        app.processEvents()
        if window.worker is None:
            break
        QTest.qWait(10)
    assert messages and '同一性' in messages[0]
    assert source.read_text() == 'different'
    assert not source.with_name('original_001.txt').exists()
    assert not window.engine.log.exists()


def test_numbering_with_custom_text(window, tmp_path):
    pdf = tmp_path / 'scan.pdf'
    txt = tmp_path / 'memo.txt'
    pdf.write_text('PDF')
    txt.write_text('TXT')
    window.add([pdf, txt])
    window.fields['number'].setChecked(True)
    mode = window.fields['number_base']
    text = window.fields['number_text']
    assert not text.isEnabled()
    assert window.table.item(0, 2).text() == 'scan_001.pdf'

    mode.setCurrentText('新しい文字列を使う')
    assert text.isEnabled() and not window.go.isEnabled()
    assert '新しい文字列を入力' in window.errors[0]
    text.setText('報告書')
    assert [window.table.item(i, 2).text() for i in range(2)] == ['報告書_001.pdf', '報告書_002.txt']

    window.fields['front'].setChecked(True)
    window.fields['start'].setValue(5)
    window.fields['step'].setValue(2)
    window.fields['sep'].setText('-')
    assert [window.table.item(i, 2).text() for i in range(2)] == ['005-報告書.pdf', '007-報告書.txt']

    mode.setCurrentText('連番のみ')
    assert not text.isEnabled() and window.table.item(0, 2).text() == '005.pdf'
    mode.setCurrentText('新しい文字列を使う')
    window.engine.run(window.pairs, expected=window.preview_identities)
    assert (tmp_path / '005-報告書.pdf').read_text() == 'PDF'
    assert (tmp_path / '007-報告書.txt').read_text() == 'TXT'
    window.engine.undo()
    assert pdf.read_text() == 'PDF' and txt.read_text() == 'TXT'
