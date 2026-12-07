import os, sys
from threading import Event
from pathlib import Path
from PySide6.QtWidgets import *
from difflib import SequenceMatcher
from html import escape

from PySide6.QtCore import Qt, QDate, QMimeData, QThread, Signal
from PySide6.QtGui import QDrag, QColor, QTextDocument, QPalette
from PySide6.QtWidgets import QStyle, QStyleOptionViewItem
from engine import validation_errors, natural, filename_error, identity, key, reject_links
from dialogs import AddonDialogs
from file_scanner import scan
from history_manager import HistoryEngine
from preset_manager import Presets, read_json
from rule_engine import RuleEngine, legacy_rules

VERSION = '0.3.0'


class PreviewTable(QTableWidget):
    filesDropped = Signal(list)
    rowMoved = Signal(int, int)
    mime_type = 'application/x-batch-renamer-row'

    def startDrag(self, supported_actions):
        row = self.currentRow()
        if row < 0:
            return
        mime = QMimeData()
        mime.setData(self.mime_type, str(row).encode('ascii'))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.MoveAction)

    def accepts(self, event):
        return event.mimeData().hasUrls() or (
            event.source() is self and event.mimeData().hasFormat(self.mime_type)
        )

    def dragEnterEvent(self, event):
        if self.accepts(event):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if self.accepts(event):
            event.acceptProposedAction()

    def dropEvent(self, event):
        if not self.accepts(event):
            return
        mime = event.mimeData()
        if mime.hasUrls():
            self.filesDropped.emit([u.toLocalFile() for u in mime.urls() if u.isLocalFile()])
        else:
            source = int(bytes(mime.data(self.mime_type)))
            point = event.position().toPoint()
            row = self.rowAt(point.y())
            boundary = self.rowCount()
            if row >= 0:
                boundary = row + (point.y() >= self.rowViewportPosition(row) + self.rowHeight(row) / 2)
            self.rowMoved.emit(source, boundary - (source < boundary))
        event.acceptProposedAction()


def difference(before, after):
    old, new = [], []
    for tag, i, j, k, l in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        left, right = escape(before[i:j]), escape(after[k:l])
        old.append(left if tag == 'equal' else f'<span style="background:#fce8e6;color:#92251b">{left}</span>')
        new.append(right if tag == 'equal' else f'<span style="background:#dbeafe;color:#17468c">{right}</span>')
    return ''.join(old), ''.join(new)


class DifferenceDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        markup = index.data(Qt.UserRole)
        if not markup:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ''
        style = opt.widget.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        doc = QTextDocument()
        doc.setDefaultFont(opt.font)
        doc.setDocumentMargin(0)
        role = QPalette.HighlightedText if opt.state & QStyle.State_Selected else QPalette.Text
        color = opt.palette.color(role).name()
        doc.setHtml(f'<span style="white-space:pre;color:{color}">{markup}</span>')
        painter.save()
        painter.setClipRect(opt.rect)
        painter.translate(opt.rect.left() + 5, opt.rect.top() + (opt.rect.height() - doc.size().height()) / 2)
        doc.drawContents(painter)
        painter.restore()


class Operation(QThread):
    progress = Signal(int, int)

    def __init__(self, action, parent):
        super().__init__(parent)
        self.action = action
        self.error = None
        self.result = None
        self.cancel = Event()

    def run(self):
        try:
            self.result = self.action(self.progress.emit, self.cancel.is_set)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class Window(QWidget, AddonDialogs):
    def __init__(self):
        super().__init__(); self.setWindowTitle(f'ファイル名一括変更 {VERSION}'); self.resize(1080, 700); self.setAcceptDrops(True)
        self.paths=[]; self.registered=[]; self.registration_keys=set(); self.excluded=set(); self.worker=None; self.engine=HistoryEngine(Path(os.getenv('LOCALAPPDATA',str(Path.home())))/'BatchRenamer'); self.busy=False
        self.rules = []
        self.scan_settings = dict(recursive=False, depth=None, excluded=[], hidden_files=False, hidden_folders=False)
        self.sort_reverse = False
        self.selected_preset = ''
        self.mapping_data = None
        self.mapping_excluded = set()
        self.file_ids = set()
        self.settings_path = self.engine.folder / 'settings.json'
        self.presets = Presets(self.engine.folder, self.engine.lock)
        self.settings_read_error = False
        layout=QVBoxLayout(self); bar=QHBoxLayout(); layout.addLayout(bar)
        def button(text,fn,where=bar):
            w=QPushButton(text); w.clicked.connect(fn); where.addWidget(w); return w
        button('ファイル追加',lambda:self.add(QFileDialog.getOpenFileNames(self,'ファイル選択')[0])); button('フォルダー指定',self.folder); button('一覧クリア',self.clear)
        self.filter=QLineEdit(); self.filter.setPlaceholderText('拡張子（例 pdf）'); bar.addWidget(self.filter)
        mode_bar = QHBoxLayout()
        layout.addLayout(mode_bar)
        for label, callback in [
            ('複数ルール', self.configure_rules), ('プリセット', self.manage_presets),
            ('サブフォルダー', self.configure_scan), ('Excel・CSV読み込み', self.configure_mapping),
            ('Excel・CSV書き出し', self.export_preview), ('変更履歴', self.manage_history),
            ('通常モード', self.normal_mode),
        ]:
            button(label, callback, mode_bar)
        self.mode_label = QLabel('通常モード')
        mode_bar.addWidget(self.mode_label)
        bar.addStretch(); sortbar=QHBoxLayout(); layout.addLayout(sortbar)
        self.sort=QComboBox(); self.sort.addItems(['登録順','ファイル名','作成日時','更新日時','サイズ']); sortbar.addWidget(QLabel('並べ替え')); sortbar.addWidget(self.sort); button('昇順',lambda:self.reorder(False),sortbar); button('降順',lambda:self.reorder(True),sortbar); button('登録順に戻す',self.restore_order,sortbar); button('↑',lambda:self.shift(-1),sortbar); button('↓',lambda:self.shift(1),sortbar); sortbar.addStretch()
        tabs=QTabWidget(); layout.addWidget(tabs); self.fields={}
        def new_tab(label):
            page = QWidget()
            form = QFormLayout(page)
            tabs.addTab(page, label)
            return form
        form = new_tab('文字列')
        def field(k,label,w):
            self.fields[k]=w; form.addRow(label,w)
            if isinstance(w,QComboBox):w.currentTextChanged.connect(self.preview)
            elif isinstance(w,QCheckBox):w.toggled.connect(self.preview)
            elif isinstance(w,QSpinBox):w.valueChanged.connect(self.preview)
            elif isinstance(w,QDateEdit):w.dateChanged.connect(self.preview)
            else:w.textChanged.connect(self.preview)
        def combo(items):w=QComboBox();w.addItems(items);return w
        def spin(v,lo,hi):w=QSpinBox();w.setRange(lo,hi);w.setValue(v);return w
        def check(v=False):w=QCheckBox();w.setChecked(v);return w
        field('mode','文字列操作',combo(['なし','置換','削除','先頭追加','末尾追加','全面変更','先頭削除','末尾削除','位置挿入'])); field('a','検索文字／追加文字／削除数',QLineEdit());field('b','置換文字／挿入位置（0始まり）',QLineEdit());field('case','大文字小文字を区別',check())
        form = new_tab('連番')
        field('number','連番',check());field('start','開始番号',spin(1,0,999999999));field('digits','桁数',spin(3,1,12));field('step','増加間隔',spin(1,1,999999));field('sep','連番区切り',QLineEdit('_'));field('front','連番を先頭に',check())
        number_base = combo(['元の名前を使う', '新しい文字列を使う', '連番のみ'])
        field('number_base', '連番に使う名前', number_base)
        number_text = QLineEdit()
        number_text.setPlaceholderText('例：報告書')
        field('number_text', '新しい文字列', number_text)

        def update_number_text():
            number_text.setEnabled(self.fields['number'].isChecked() and number_base.currentIndex() == 1)

        number_base.currentIndexChanged.connect(update_number_text)
        self.fields['number'].toggled.connect(update_number_text)
        self.update_number_text = update_number_text
        update_number_text()
        field('per_folder', 'フォルダーごとに採番', check())
        form = new_tab('日付')
        field('date','日付追加',check());field('datekind','日付の種類',combo(['現在日','作成日','更新日','任意']));field('custom','任意日',QDateEdit(QDate.currentDate()));field('format','日付形式',combo(['%Y%m%d','%Y-%m-%d','%Y_%m_%d','%y%m%d','%Y年%m月%d日']));field('datesep','日付区切り',QLineEdit('_'));field('datefront','日付を先頭に',check(True))
        self.table = PreviewTable(0, 6)
        self.table.setHorizontalHeaderLabels(['対象','変更前','変更後','拡張子','保存場所','状態'])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setDragDropMode(QAbstractItemView.DragDrop)
        self.table.setDragEnabled(True)
        self.table.setAcceptDrops(True)
        self.table.setToolTip('行をドラッグして並べ替え、またはファイルをドロップして登録できます。名前の赤は削除・置換前、青は追加・置換後です。')
        self.table.filesDropped.connect(self.add)
        self.table.rowMoved.connect(self.move_row)
        self.table.itemChanged.connect(self.changed)
        self.table.itemDoubleClicked.connect(self.row_detail)
        delegate = DifferenceDelegate(self.table)
        self.table.setItemDelegateForColumn(1, delegate)
        self.table.setItemDelegateForColumn(2, delegate)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        for col, width in [(1, 200), (2, 220), (3, 70), (5, 115)]:
            self.table.setColumnWidth(col, width)
        layout.addWidget(self.table, 1)
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        self.status = QLabel()
        bottom.addWidget(self.status, 1)
        self.details = button('エラー詳細', self.show_errors, bottom)
        self.recover_button = button('中断した処理を復元', self.recover, bottom)
        self.undo_button = button('元に戻す', self.undo, bottom)
        self.go = button('変更を実行', self.execute, bottom)
        self.go.setStyleSheet('QPushButton:enabled { background:#245cbb;color:white;padding:5px 12px; }')
        if self.settings_path.exists():
            try:
                self.load_settings(read_json(self.settings_path))
            except (ValueError, OSError) as exc:
                self.settings_read_error = True
                from PySide6.QtCore import QTimer
                detail = str(exc)
                QTimer.singleShot(0, lambda: self.message('設定を読み込めません', detail))
        self.preview()
        self.filter.textChanged.connect(self.settings_changed)
        self.sort.currentIndexChanged.connect(self.settings_changed)
        for widget in self.fields.values():
            if isinstance(widget, QComboBox):
                signal = widget.currentTextChanged
            elif isinstance(widget, QCheckBox):
                signal = widget.toggled
            elif isinstance(widget, QSpinBox):
                signal = widget.valueChanged
            elif isinstance(widget, QDateEdit):
                signal = widget.dateChanged
            else:
                signal = widget.textChanged
            signal.connect(self.legacy_settings_changed)

    def legacy_settings_changed(self, *args):
        self.selected_preset = ''
        self.persist_settings()

    def normal_mode(self):
        self.mapping_data = None
        self.mode_label.setText('通常モード')
        self.mapping_excluded = set()
        self.preview()

    def preview_paths(self):
        if self.mapping_data:
            return list(self.mapping_data[0]) + self.mapping_data[1]
        return self.paths

    def config(self):
        settings = {k:w.currentText() if isinstance(w,QComboBox) else w.isChecked() if isinstance(w,QCheckBox) else w.value() if isinstance(w,QSpinBox) else w.date().toString('yyyy-MM-dd') if isinstance(w,QDateEdit) else w.text() for k,w in self.fields.items()}
        base = self.fields['number_base'].currentIndex()
        settings['keep'] = base == 0
        if base != 1:
            settings['number_text'] = None
        return settings

    def add(self, paths):
        for path in paths:
            p = Path(path).absolute()
            try:
                reject_links(p)
                if not p.is_file():
                    continue
                info = identity(p)
            except (OSError, ValueError):
                continue
            fid = tuple(info[:2]) if info[1] else key(p)
            if key(p) not in self.registration_keys and fid not in self.file_ids:
                self.paths.append(p)
                self.registered.append(p)
                self.registration_keys.add(key(p))
                self.file_ids.add(fid)
        if self.sort.currentIndex() != 0 or self.sort_reverse:
            self.reorder(self.sort_reverse, user=False)
        else:
            self.preview()

    def folder(self):
        directory = QFileDialog.getExistingDirectory(self, 'フォルダー指定')
        if not directory:
            return
        options = dict(self.scan_settings, extensions=self.filter.text())

        def complete(result):
            files, errors = result
            self.add(files)
            if errors:
                try:
                    with self.engine.lock():
                        logs = self.engine.folder / 'logs'
                        logs.mkdir(exist_ok=True)
                        with (logs / 'scan.log').open('a', encoding='utf-8') as handle:
                            handle.write(self.engine.timestamp() + '\n' + '\n'.join(errors) + '\n')
                except (OSError, RuntimeError) as exc:
                    errors.append(f'検索ログを保存できません: {exc}')
                self.message('読み込めない場所があります', '\n'.join(errors))

        self.start_job(lambda progress, cancelled: scan(directory, **options, progress=progress,
                                                       cancelled=cancelled), complete)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.add([url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()])
        event.acceptProposedAction()

    def clear(self):
        self.paths.clear()
        self.registered.clear()
        self.registration_keys.clear()
        self.file_ids.clear()
        self.excluded.clear()
        self.normal_mode()

    def restore_order(self):
        self.paths[:] = self.registered
        self.sort_reverse = False
        self.sort.setCurrentIndex(0)
        self.settings_changed()

    def reorder(self, reverse, *, user=True):
        self.sort_reverse = reverse
        index = self.sort.currentIndex()
        if index == 0:
            self.paths[:] = reversed(self.registered) if reverse else self.registered
        else:
            def sort_key(path):
                if index == 1:
                    return natural(path.name)
                st = path.stat()
                return (getattr(st, 'st_birthtime', st.st_ctime), st.st_mtime, st.st_size)[index - 2]
            try:
                self.paths[:] = sorted(self.paths, key=sort_key, reverse=reverse)
            except OSError as exc:
                self.message('並べ替えできません', str(exc))
        self.settings_changed() if user else self.preview()

    def move_row(self, source, target):
        if not self.mapping_data and 0 <= source < len(self.paths) and 0 <= target < len(self.paths) and source != target:
            self.paths.insert(target, self.paths.pop(source))
            self.preview()
            self.table.selectRow(target)

    def shift(self, delta):
        row = self.table.currentRow()
        self.move_row(row, row + delta)

    def changed(self, item):
        if self.busy or item.column() != 0:
            return
        path = self.preview_paths()[item.row()]
        if self.mapping_data and path in self.mapping_data[1]:
            return
        excluded = self.mapping_excluded if self.mapping_data else self.excluded
        if item.checkState() == Qt.Checked:
            excluded.discard(path)
        else:
            excluded.add(path)
        self.preview()

    def preview(self, *args):
        if not hasattr(self, 'table'):
            return
        self.busy = True
        self.table.setUpdatesEnabled(False)
        try:
            self.update_preview()
        finally:
            self.table.setUpdatesEnabled(True)
            self.busy = False

    def update_preview(self):
        paths = self.preview_paths()
        excluded = (self.mapping_excluded | set(self.mapping_data[1])) if self.mapping_data else self.excluded
        self.table.setRowCount(len(paths))
        self.pairs = []
        self.errors = {}
        self.preview_identities = {}
        row_numbers = []
        names = {}
        rule_engine = RuleEngine(self.active_rules())
        for row, path in enumerate(paths):
            if path in excluded:
                continue
            try:
                name = self.mapping_data[0][path].name if self.mapping_data else rule_engine.name(path)
                reject_links(path)
                file_identity = identity(path)
                reason = filename_error(name)
                if reason:
                    raise ValueError(f'{reason}（変更後: {name}）')
                target = path.with_name(name)
                names[row] = name
                self.pairs.append((path, target))
                if path.name != name:
                    self.preview_identities[str(path)] = file_identity
                row_numbers.append(row)
            except (OSError, ValueError) as exc:
                self.errors[row] = f'{exc}\n変更元: {path}'
        for index, error in validation_errors(self.pairs).items():
            self.errors[row_numbers[index]] = error

        for row, path in enumerate(paths):
            active = path not in excluded
            name = names.get(row, path.name)
            error = self.errors.get(row)
            state = 'エラー' if error else '対象外' if not active else '変更なし' if name == path.name else '変更可能'
            item = QTableWidgetItem()
            if self.mapping_data and path in self.mapping_data[1]:
                item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)
            else:
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if active else Qt.Unchecked)
            self.table.setItem(row, 0, item)
            old, new = difference(path.name, name) if path.name != name else ('', '')
            for col, value in enumerate([path.name, name, path.suffix, str(path.parent), state], 1):
                cell = QTableWidgetItem(value)
                cell.setToolTip(error or value)
                if col in (1, 2) and old:
                    cell.setData(Qt.UserRole, old if col == 1 else new)
                if col == 5 and error:
                    cell.setForeground(QColor('#b42318'))
                self.table.setItem(row, col, cell)
        pending = self.engine.log.exists()
        count = len(paths) - len(excluded)
        error_count = len(self.errors) + (len(self.mapping_data[2]) if self.mapping_data else 0)
        self.status.setText(f'登録 {len(paths)} 件 ｜ 対象 {count} 件 ｜ エラー {error_count} 件')
        self.details.setEnabled(bool(error_count))
        self.recover_button.setVisible(pending)
        self.undo_button.setEnabled(not pending and bool(self.engine.latest()))
        self.go.setEnabled(not pending and not error_count and any(str(a) != str(b) for a, b in self.pairs))

    def message(self, title, detail):
        box = QMessageBox(QMessageBox.Warning, 'ファイル名一括変更', title, parent=self)
        box.setTextFormat(Qt.PlainText)
        box.setDetailedText(detail)
        box.exec()

    def row_detail(self, item):
        if item.row() in self.errors:
            self.message(f'{item.row() + 1}行目のエラー', self.errors[item.row()])

    def show_errors(self):
        self.message('変更条件を確認してください', self.mapping_error_text() + '\n' + '\n\n'.join(
            f'{row + 1}行目\n{error}' for row, error in sorted(self.errors.items())
        ))

    def active_rules(self):
        return legacy_rules(self.config()) + self.rules

    def start(self, action, message, clear=False):
        self.start_job(lambda progress, cancelled: action(), lambda result: self.clear() if clear else self.preview(),
                       message, can_cancel=False)

    def start_job(self, action, complete, message='', can_cancel=True):
        if self.worker is not None:
            return
        self.worker = Operation(action, self)
        progress_box = QProgressDialog('処理中…', '中止', 0, 0, self)
        progress_box.setWindowTitle('ファイル名一括変更')
        progress_box.setWindowModality(Qt.ApplicationModal)
        progress_box.setMinimumDuration(0)
        progress_box.setAutoClose(False)
        progress_box.setAutoReset(False)
        if can_cancel:
            progress_box.canceled.connect(self.worker.cancel.set)
        else:
            progress_box.setCancelButton(None)

        def progress(done, total):
            if total:
                progress_box.setRange(0, total)
                progress_box.setValue(done)
            progress_box.setLabelText(f'処理中… {done}' + (f' / {total}' if total else ' 件'))

        def finished():
            worker = self.worker
            self.worker = None
            progress_box.hide()
            progress_box.deleteLater()
            worker.deleteLater()
            if worker.error:
                self.preview()
                self.message('処理を完了できませんでした', worker.error)
            elif not worker.cancel.is_set() or message:
                complete(worker.result)
                if message:
                    QMessageBox.information(self, '完了', message)
            else:
                self.preview()

        self.worker.progress.connect(progress)
        self.worker.finished.connect(finished)
        progress_box.show()
        self.worker.start()

    def closeEvent(self, event):
        if self.worker is not None:
            event.ignore()
        else:
            super().closeEvent(event)

    def execute(self):
        if not self.go.isEnabled() or self.worker is not None:
            return
        pairs = list(self.pairs)
        expected = self.preview_identities.copy()
        count = sum(str(a) != str(b) for a, b in pairs)
        if QMessageBox.question(self, '確認', f'{count}件のファイル名を変更しますか？') == QMessageBox.Yes:
            preset = '' if self.mapping_data else self.selected_preset
            rules = [{'mode': 'Excel・CSV対応表', 'root': str(self.mapping_data[3])}] if self.mapping_data else self.active_rules()
            self.start_job(lambda progress, cancelled: self.engine.run(
                pairs, expected=expected, preset=preset, rules=rules, progress=progress, cancelled=cancelled),
                lambda result: self.clear(), f'{count}件のファイル名を変更しました。')

    def undo(self):
        operation = self.engine.latest()
        if not operation:
            return
        try:
            pairs, _ = self.engine.restore_plan(operation)
        except (OSError, ValueError) as exc:
            self.message('復元を実行できません', str(exc))
            return
        contents = '\n'.join(f'{a.name} → {b.name}' for a, b in pairs[:10])
        if len(pairs) > 10:
            contents += f'\nほか {len(pairs) - 10} 件（全件は変更履歴で確認できます）'
        if QMessageBox.question(self, '復元プレビュー', f'直前の変更 {len(pairs)} 件を取り消しますか？\n\n{contents}') == QMessageBox.Yes:
            self.start_job(lambda progress, cancelled: self.engine.restore(operation, progress=progress, cancelled=cancelled),
                           lambda result: self.clear(), '直前の変更を取り消しました。')

    def recover(self):
        if QMessageBox.question(self, '確認', '中断した処理の記録を確認し、復元または完了処理を行いますか？') == QMessageBox.Yes:
            self.start(self.engine.recover, '中断した処理の復元または完了手続きが終了しました。')

if __name__ == '__main__':
    app = QApplication(sys.argv)
    app.setApplicationVersion(VERSION)
    if hasattr(app.styleHints(), 'setColorScheme'):
        app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    try:
        window = Window()
    except Exception as exc:
        box = QMessageBox(QMessageBox.Critical, '起動できません', '履歴または設定の保存先を確認してください。')
        box.setDetailedText(str(exc))
        box.exec()
        sys.exit(1)
    window.show()
    sys.exit(app.exec())
