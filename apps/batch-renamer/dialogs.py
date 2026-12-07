from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import Qt, QDate, QSignalBlocker
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton,
    QSpinBox, QVBoxLayout,
)

from mapping_table import COLUMNS, ENCODINGS, FORMULA, export, mapping, rows_from, sheets
from preset_manager import validate_settings, write_json


def buttons(layout, entries):
    for label, callback in entries:
        button = QPushButton(label)
        button.clicked.connect(callback)
        layout.addWidget(button)


def dialog(parent, title, size=None):
    window = QDialog(parent)
    window.setWindowTitle(title)
    if size:
        window.resize(*size)
    return window, QVBoxLayout(window)


def accept_buttons(window, layout):
    box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    box.button(QDialogButtonBox.Ok).setText('OK')
    box.button(QDialogButtonBox.Cancel).setText('キャンセル')
    box.accepted.connect(window.accept)
    box.rejected.connect(window.reject)
    layout.addWidget(box)


def combo(items):
    control = QComboBox()
    control.addItems(items)
    return control


def checked(value):
    control = QCheckBox()
    control.setChecked(value)
    return control


def spin(value, minimum, maximum):
    control = QSpinBox()
    control.setRange(minimum, maximum)
    control.setValue(value)
    return control


def editable_rule(parent, category, rule):
    window, layout = dialog(parent, 'ルール編集')
    form = QFormLayout()
    layout.addLayout(form)
    if category not in ('連番', '日付追加'):
        modes = {'文字列置換': ['置換'], '文字列削除': ['削除', '先頭削除', '末尾削除'],
                 '文字列追加': ['先頭追加', '末尾追加', '位置挿入'], 'ファイル名全体': ['全面変更']}
        mode = combo(modes[category])
        mode.setCurrentText(rule.get('mode', modes[category][0]))
        a, b = QLineEdit(rule.get('a', '')), QLineEdit(rule.get('b', ''))
        case = checked(rule.get('case', False))
        for label, control in [('操作', mode), ('検索・追加文字／削除文字数', a),
                               ('置換後の文字／挿入位置（0始まり）', b), ('大文字小文字を区別', case)]:
            form.addRow(label, control)

        def result():
            return dict(mode=mode.currentText(), a=a.text(), b=b.text(), case=case.isChecked())

    elif category == '連番':
        start = spin(rule.get('start', 1), 0, 999999999)
        digits = spin(rule.get('digits', 3), 1, 12)
        step = spin(rule.get('step', 1), 1, 999999)
        sep = QLineEdit(rule.get('sep', '_'))
        front = checked(rule.get('front', False))
        per_folder = checked(rule.get('per_folder', False))
        base = combo(['現在の名前を使う', '新しい文字列を使う', '連番のみ'])
        text = QLineEdit(rule.get('number_text') or '')
        base.setCurrentIndex(1 if rule.get('number_text') is not None else 0 if rule.get('keep', True) else 2)
        base.currentIndexChanged.connect(lambda index: text.setEnabled(index == 1))
        text.setEnabled(base.currentIndex() == 1)
        for label, control in [('開始番号', start), ('桁数', digits), ('増加間隔', step), ('区切り', sep),
                               ('先頭に追加', front), ('フォルダーごとに採番', per_folder),
                               ('連番に使う名前', base), ('新しい文字列', text)]:
            form.addRow(label, control)

        def result():
            return dict(number=True, start=start.value(), digits=digits.value(), step=step.value(),
                        sep=sep.text(), front=front.isChecked(), keep=base.currentIndex() == 0,
                        number_text=text.text() if base.currentIndex() == 1 else None,
                        per_folder=per_folder.isChecked())
    else:
        kind = combo(['現在日', '作成日', '更新日', '任意'])
        kind.setCurrentText(rule.get('datekind', '現在日'))
        date = QDateEdit(QDate.fromString(rule['custom'], 'yyyy-MM-dd') if 'custom' in rule else QDate.currentDate())
        style = combo(['%Y%m%d', '%Y-%m-%d', '%Y_%m_%d', '%y%m%d', '%Y年%m月%d日'])
        style.setCurrentText(rule.get('format', '%Y%m%d'))
        sep = QLineEdit(rule.get('datesep', '_'))
        front = checked(rule.get('datefront', True))
        for label, control in [('日付の種類', kind), ('任意の日付', date), ('表示形式', style),
                               ('区切り', sep), ('先頭に追加', front)]:
            form.addRow(label, control)

        def result():
            return dict(date=True, datekind=kind.currentText(), custom=date.date().toString('yyyy-MM-dd'),
                        format=style.currentText(), datesep=sep.text(), datefront=front.isChecked())
    accept_buttons(window, layout)
    if window.exec() == QDialog.Accepted:
        return dict(result(), enabled=rule.get('enabled', True))
    return None


def rule_category(rule):
    if rule.get('number'):
        return '連番'
    if rule.get('date'):
        return '日付追加'
    mode = rule.get('mode', '')
    if mode == '置換':
        return '文字列置換'
    if '削除' in mode:
        return '文字列削除'
    if mode == '全面変更':
        return 'ファイル名全体'
    return '文字列追加'


class AddonDialogs:
    def configure_rules(self):
        window, layout = dialog(self, '複数ルール設定', (540, 420))
        layout.addWidget(QLabel('従来の「文字列」「連番」「日付」の後に、上から順に適用します。'))
        listing = QListWidget()
        listing.setDragDropMode(QAbstractItemView.InternalMove)
        layout.addWidget(listing)

        def make_item(rule, index=None):
            label = rule.get('mode') or rule_category(rule)
            if rule.get('a'):
                label += '  ' + rule['a']
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, rule)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if rule.get('enabled', True) else Qt.Unchecked)
            listing.insertItem(listing.count() if index is None else index, item)
            return item

        def update(*args):
            self.rules = [dict(listing.item(i).data(Qt.UserRole),
                               enabled=listing.item(i).checkState() == Qt.Checked)
                          for i in range(listing.count())]
            self.settings_changed()

        for rule in self.rules:
            make_item(rule)
        listing.model().rowsMoved.connect(update)
        listing.itemChanged.connect(update)

        def add():
            categories = ['文字列置換', '文字列削除', '文字列追加', 'ファイル名全体', '連番', '日付追加']
            category, ok = QInputDialog.getItem(window, '追加', 'ルールの種類', categories, editable=False)
            if ok:
                rule = editable_rule(window, category, {})
                if rule:
                    listing.setCurrentItem(make_item(rule))
                    update()

        def edit(*args):
            index = listing.currentRow()
            if index >= 0:
                item = listing.item(index)
                rule = dict(item.data(Qt.UserRole), enabled=item.checkState() == Qt.Checked)
                changed = editable_rule(window, rule_category(rule), rule)
                if changed:
                    listing.takeItem(index)
                    listing.setCurrentItem(make_item(changed, index))
                    update()

        def shift(delta):
            index = listing.currentRow()
            target = index + delta
            if index >= 0 and 0 <= target < listing.count():
                listing.insertItem(target, listing.takeItem(index))
                listing.setCurrentRow(target)
                update()

        def delete():
            if listing.currentRow() >= 0:
                listing.takeItem(listing.currentRow())
                update()

        def duplicate():
            index = listing.currentRow()
            if index >= 0:
                item = listing.item(index)
                rule = dict(item.data(Qt.UserRole), enabled=item.checkState() == Qt.Checked)
                listing.setCurrentItem(make_item(rule, index + 1))
                update()

        def clear_rules():
            listing.clear()
            update()

        bar = QHBoxLayout()
        layout.addLayout(bar)
        buttons(bar, [('追加', add), ('編集', edit), ('複製', duplicate), ('削除', delete),
                      ('↑', lambda: shift(-1)), ('↓', lambda: shift(1)), ('全クリア', clear_rules)])
        def transfer_legacy():
            legacy_count = len(self.active_rules()) - len(self.rules)
            if not legacy_count:
                return
            legacy = self.active_rules()[:legacy_count]
            with QSignalBlocker(self.fields['mode']), QSignalBlocker(self.fields['number']), QSignalBlocker(self.fields['date']):
                self.fields['mode'].setCurrentIndex(0)
                self.fields['number'].setChecked(False)
                self.fields['date'].setChecked(False)
            self.update_number_text()
            for index, rule in enumerate(legacy):
                make_item(rule, index)
            update()

        buttons(layout, [('従来の設定をルール一覧に移す', transfer_legacy), ('閉じる', window.accept)])
        listing.itemDoubleClicked.connect(edit)
        window.exec()

    def configure_scan(self):
        window, layout = dialog(self, 'サブフォルダー設定')
        form = QFormLayout()
        layout.addLayout(form)
        options = self.scan_settings
        recursive = checked(options['recursive'])
        unlimited = checked(options['depth'] is None)
        depth = spin(options['depth'] or 0, 0, 32767)
        excluded = QPlainTextEdit('\n'.join(options['excluded']))
        hidden_files = checked(options['hidden_files'])
        hidden_folders = checked(options['hidden_folders'])
        for label, control in [('サブフォルダーを含める', recursive), ('全階層', unlimited),
                               ('最大階層（指定フォルダーは0）', depth), ('対象外フォルダー（1行に1件）', excluded),
                               ('隠しファイルを含める', hidden_files), ('隠しフォルダーを含める', hidden_folders)]:
            form.addRow(label, control)
        accept_buttons(window, layout)
        if window.exec() == QDialog.Accepted:
            self.scan_settings = dict(recursive=recursive.isChecked(), depth=None if unlimited.isChecked() else depth.value(),
                                      excluded=[line.strip() for line in excluded.toPlainText().splitlines() if line.strip()],
                                      hidden_files=hidden_files.isChecked(), hidden_folders=hidden_folders.isChecked())
            self.settings_changed()

    def settings(self):
        return dict(rules=deepcopy(self.rules), config=self.config(), scan=deepcopy(self.scan_settings),
                    filter=self.filter.text(), sort=self.sort.currentIndex(), reverse=self.sort_reverse)

    def load_settings(self, settings):
        validate_settings(settings)
        self.rules = settings['rules']
        self.scan_settings = settings['scan']
        with QSignalBlocker(self.filter), QSignalBlocker(self.sort):
            self.filter.setText(settings['filter'])
            self.sort.setCurrentIndex(settings['sort'])
        for name, value in settings['config'].items():
            if name not in self.fields:
                continue
            widget = self.fields[name]
            with QSignalBlocker(widget):
                if isinstance(widget, QCheckBox):
                    widget.setChecked(value)
                elif isinstance(widget, QComboBox):
                    widget.setCurrentText(value)
                elif isinstance(widget, QSpinBox):
                    widget.setValue(value)
                elif isinstance(widget, QDateEdit):
                    widget.setDate(QDate.fromString(value, 'yyyy-MM-dd'))
                else:
                    widget.setText(value or '')
        self.update_number_text()
        self.sort_reverse = settings['reverse']

    def settings_changed(self, *args):
        self.selected_preset = ''
        self.preview()
        self.persist_settings()

    def persist_settings(self):
        if self.settings_read_error:
            return
        try:
            with self.engine.lock():
                write_json(self.settings_path, self.settings())
        except (OSError, ValueError, RuntimeError) as exc:
            self.status.setText(f'設定を保存できません: {exc}')

    def manage_presets(self):
        window, layout = dialog(self, 'プリセット管理', (600, 390))
        listing = QListWidget()
        layout.addWidget(listing)
        description = QLabel()
        description.setTextFormat(Qt.PlainText)
        description.setWordWrap(True)
        layout.addWidget(description)
        store = self.presets

        def refresh():
            listing.clear()
            for name, item in sorted(store.list().items(), key=lambda pair: (not pair[1]['favorite'], pair[0].casefold())):
                row = QListWidgetItem(('★ ' if item['favorite'] else '') + name)
                row.setData(Qt.UserRole, name)
                listing.addItem(row)

        def selected():
            row = listing.currentItem()
            if row is None:
                raise ValueError('プリセットを選択してください')
            return store.list()[row.data(Qt.UserRole)]

        def display(row):
            description.setText(store.list()[row.data(Qt.UserRole)]['description'] if row else '')

        def action(callback):
            def invoke():
                try:
                    callback()
                except (OSError, ValueError, RuntimeError, KeyError) as exc:
                    self.message('プリセットを操作できません', str(exc))
            return invoke

        def save(mode):
            item = selected() if mode != '新規保存' else None
            name, ok = QInputDialog.getText(window, mode, 'プリセット名', text=item['name'] if item else '')
            if not ok:
                return
            notes = item['description'] if item else ''
            if mode in ('新規保存', '上書き'):
                notes, ok = QInputDialog.getMultiLineText(window, mode, '説明', notes)
                if not ok:
                    return
            settings = self.settings() if mode in ('新規保存', '上書き') else item['settings']
            store.save(name, notes, settings, old=item['name'] if mode in ('上書き', '名前変更') else None,
                       favorite=item['favorite'] if mode == '複製' else None)
            refresh()

        def load():
            item = selected()
            self.load_settings(item['settings'])
            self.selected_preset = item['name']
            self.reorder(self.sort_reverse, user=False)
            self.persist_settings()
            window.accept()

        def favorite():
            item = selected()
            store.save(item['name'], item['description'], item['settings'], old=item['name'],
                       favorite=not item['favorite'])
            refresh()

        def delete():
            item = selected()
            if QMessageBox.question(window, '確認', '選択したプリセットを削除しますか？') == QMessageBox.Yes:
                store.delete(item['name'])
                refresh()

        def transfer(is_import):
            filename = (QFileDialog.getOpenFileName if is_import else QFileDialog.getSaveFileName)(
                window, 'プリセットJSON', '', 'JSON (*.json)')[0]
            if filename:
                if is_import:
                    store.import_file(filename)
                    refresh()
                else:
                    store.write(filename, store.list(), replace=False)

        listing.currentItemChanged.connect(lambda current, previous: action(lambda: display(current))())
        for entries in [
            [(label, action(lambda label=label: save(label))) for label in ('新規保存', '上書き', '名前変更', '複製')],
            [('読み込み', action(load)), ('お気に入り切替', action(favorite)), ('削除', action(delete)),
             ('JSON読込', action(lambda: transfer(True))), ('JSON出力', action(lambda: transfer(False)))],
        ]:
            bar = QHBoxLayout()
            layout.addLayout(bar)
            buttons(bar, entries)
        try:
            refresh()
        except (OSError, ValueError) as exc:
            self.message('プリセットを読み込めません', str(exc))
            return
        window.exec()

    def configure_mapping(self):
        window, layout = dialog(self, 'Excel・CSV読み込み')
        form = QFormLayout()
        layout.addLayout(form)
        source = QLineEdit()
        root = QLineEdit()
        encoding = combo(ENCODINGS)
        sheet = combo([])
        info = QLabel('')
        columns = [combo(['未指定']) for _ in COLUMNS]
        loaded = None

        def choose_source():
            path, _ = QFileDialog.getOpenFileName(window, '対応表', '', '対応表 (*.xlsx *.csv)')
            if path:
                source.setText(path)
                try:
                    sheet.clear()
                    sheet.addItems(sheets(path))
                except Exception as exc:
                    self.message('シートを取得できません', str(exc))

        def choose_root():
            path = QFileDialog.getExistingDirectory(window, '対象フォルダー')
            if path:
                root.setText(path)

        def headers():
            nonlocal loaded
            loaded = None
            try:
                rows = rows_from(source.text(), sheet=sheet.currentText() or None, encoding=encoding.currentText(), limit=1)
                if not rows or not rows[0]:
                    raise ValueError('対応表に見出し行がありません')
                loaded = (source.text(), sheet.currentText(), encoding.currentText(), rows[0])
                for label, selector in zip(COLUMNS, columns):
                    selector.clear()
                    selector.addItem('未指定')
                    selector.addItems([f'{i + 1}  ' + ('（数式）' if v is FORMULA else str(v or '')) for i, v in enumerate(rows[0])])
                    matches = [i + 1 for i, value in enumerate(rows[0]) if value == label]
                    selector.setCurrentIndex(matches[0] if len(matches) == 1 else 0)
                info.setText('列を確認してください。')
            except Exception as exc:
                self.message('見出しを読み込めません', str(exc))

        for label, field, choose in [('対応表', source, choose_source), ('対象フォルダー', root, choose_root)]:
            bar = QHBoxLayout()
            bar.addWidget(field)
            buttons(bar, [('参照', choose)])
            form.addRow(label, bar)
        form.addRow('文字コード', encoding)
        form.addRow('Excelのシート', sheet)
        buttons(layout, [('見出しを読み込む', headers)])
        for label, selector in zip(COLUMNS, columns):
            form.addRow(label, selector)
        layout.addWidget(info)
        accept_buttons(window, layout)
        if window.exec() != QDialog.Accepted:
            return
        selection = [widget.currentIndex() - 1 for widget in columns]
        mapped = [x for x in selection if x >= 0]
        if (loaded is None or loaded[:3] != (source.text(), sheet.currentText(), encoding.currentText())
                or not root.text() or selection[1] < 0 or selection[2] < 0 or len(set(mapped)) != len(mapped)):
            self.message('読み込み設定を確認してください', '新しい見出しを読み込み、対象フォルダーと変更前・変更後の列を一意に指定してください。')
            return
        selected = [x if x >= 0 else None for x in selection]
        base = Path(root.text()).absolute()

        def complete(result):
            pairs, excluded, errors = result
            self.mapping_excluded.clear()
            self.mapping_data = (dict(pairs), excluded, errors, base)
            self.mode_label.setText('対応表モード')
            self.preview()
            if errors:
                self.message('対応表にエラーがあります', self.mapping_error_text())

        def load_mapping(progress, cancelled):
            data = rows_from(loaded[0], sheet=loaded[1] or None, encoding=loaded[2],
                             cancelled=cancelled, progress=progress)
            if not data or data[0] != loaded[3]:
                raise ValueError('列見出しが変わりました。対応表を読み込み直してください')
            return mapping(base, data[1:], selected, progress=progress, cancelled=cancelled)

        self.start_job(load_mapping, complete)

    def mapping_error_text(self):
        if not self.mapping_data:
            return ''
        return '\n'.join(f'{line}: {error}' for line, error in self.mapping_data[2].items())

    def export_rows(self, headers, rows):
        path, selected_filter = QFileDialog.getSaveFileName(self, '書き出し', '', 'Excel (*.xlsx);;CSV (*.csv)')
        if not path:
            return
        if not Path(path).suffix:
            path += '.csv' if selected_filter.startswith('CSV') else '.xlsx'
        encoding = ENCODINGS[0]
        if Path(path).suffix.lower() == '.csv':
            encoding, ok = QInputDialog.getItem(self, '文字コード', 'CSVの文字コード', ENCODINGS, editable=False)
            if not ok:
                return
        try:
            export(path, headers, rows, encoding=encoding)
        except Exception as exc:
            self.message('書き出しできません', str(exc))

    def export_preview(self):
        kind, ok = QInputDialog.getItem(self, 'Excel・CSV書き出し', '内容',
                                        ('登録ファイル一覧', '変更前・変更後', '入力用テンプレート', '処理結果', 'エラー内容'),
                                        editable=False)
        if not ok:
            return
        if kind == '処理結果':
            records = list(self.engine.operations())
            self.export_rows(self.history_headers, self.history_rows(records[:1]))
        elif kind == 'エラー内容':
            rows = [(row + 1, error) for row, error in self.errors.items()]
            if self.mapping_data:
                rows.extend(self.mapping_data[2].items())
            self.export_rows(('行', 'エラー内容'), rows)
        elif kind == '入力用テンプレート':
            self.export_rows(COLUMNS, [])
        else:
            changed = dict(self.pairs)
            paths = self.preview_paths() if kind == '変更前・変更後' else self.paths
            rows = [(str(p.parent), p.name, changed.get(p, p).name if kind == '変更前・変更後' else '',
                     p in changed, '') for p in paths]
            self.export_rows(COLUMNS, rows)

    history_headers = ('処理ID', '実行日時', '状態', '処理対象', '成功', '失敗', '保存場所',
                       '変更前ファイル名', '変更後ファイル名', '変更前パス', '変更後パス',
                       'プリセット', 'エラー内容', '復元済み', '復元元ID')

    @staticmethod
    def history_rows(records):
        for item in records:
            for row in item['rows']:
                a, b = Path(row['a']), Path(row['b'])
                yield (item['id'], item['date'], item['status'], item['target_count'], item['success_count'],
                       item['failure_count'],
                       str(a.parent), a.name, b.name, str(a), str(b),
                       item['preset'], item['error'], bool(item['restored']), item['original'] or '')

    def manage_history(self):
        window, layout = dialog(self, '変更履歴', (820, 520))
        form = QFormLayout()
        layout.addLayout(form)
        fields = {k: QLineEdit() for k in ('date', 'filename', 'folder', 'preset')}
        for label, control in zip(('実行日（例 2026-11-30）', 'ファイル名', 'フォルダー', 'プリセット'), fields.values()):
            form.addRow(label, control)
        state = combo(['すべて', '成功', '失敗', '処理中', '復元済み', '要復元'])
        form.addRow('結果', state)
        listing = QListWidget()
        layout.addWidget(listing)
        records = []

        def refresh():
            nonlocal records
            try:
                records = list(self.engine.operations(**{k: w.text() for k, w in fields.items()},
                                                     status=state.currentText() if state.currentIndex() else ''))
                listing.clear()
                for item in records:
                    label = f'{item["date"]}  {item["status"]}  {len(item["rows"])} 件'
                    if item['original']:
                        label += '  復元操作'
                    if item['restored']:
                        label += '  復元済み'
                    listing.addItem(label + '  ' + item['preset'])
            except Exception as exc:
                self.message('履歴を読み込めません', str(exc))

        def detail():
            if listing.currentRow() < 0:
                return
            item = records[listing.currentRow()]
            detail_window, detail_layout = dialog(window, '変更履歴の詳細', (800, 420))
            text = QPlainTextEdit()
            text.setReadOnly(True)
            import json
            text.setPlainText(json.dumps(item, ensure_ascii=False, indent=2))
            detail_layout.addWidget(text)
            buttons(detail_layout, [('閉じる', detail_window.accept)])
            detail_window.exec()

        def remove(all_items=False):
            if not all_items and listing.currentRow() < 0:
                return
            if QMessageBox.question(window, '確認', '履歴を一覧から削除しますか？') != QMessageBox.Yes:
                return
            try:
                entries = list(self.engine.operations()) if all_items else [records[listing.currentRow()]]
                self.engine.delete([item['id'] for item in entries])
                refresh()
                self.preview()
            except Exception as exc:
                self.message('履歴を削除できません', str(exc))

        def restore():
            if listing.currentRow() < 0:
                return
            if self.confirm_restore(records[listing.currentRow()]['id']):
                window.accept()

        bar = QHBoxLayout()
        layout.addLayout(bar)
        buttons(bar, [('検索', refresh), ('詳細', detail), ('復元プレビュー', restore),
                      ('Excel・CSV出力', lambda: self.export_rows(self.history_headers, self.history_rows(records))),
                      ('削除', lambda: remove()), ('全履歴削除', lambda: remove(True))])
        # Qt's clicked(bool) must not choose the all-items operation.
        listing.itemDoubleClicked.connect(lambda item: detail())
        refresh()
        window.exec()

    def confirm_restore(self, operation_id):
        try:
            pairs, _ = self.engine.restore_plan(operation_id)
        except Exception as exc:
            self.message('復元を実行できません', str(exc))
            return False
        box = QMessageBox(QMessageBox.Question, '復元プレビュー', f'{len(pairs)}件を元の名前に戻しますか？',
                          QMessageBox.Yes | QMessageBox.No, self)
        box.setDefaultButton(QMessageBox.No)
        box.setDetailedText('\n'.join(f'{a} → {b.name}' for a, b in pairs))
        if box.exec() != QMessageBox.Yes:
            return False
        self.start_job(lambda progress, cancelled: self.engine.restore(operation_id, progress=progress, cancelled=cancelled),
                       lambda result: self.clear(), '変更を復元しました。')
        return True
