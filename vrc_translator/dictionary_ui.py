from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QTableWidget,
    QTableWidgetItem,QPushButton,QMessageBox,QHeaderView)
from .dictionary import load_entries, save_entries, defaults

class DictionaryDialog(QDialog):
    def __init__(self,parent=None):
        super().__init__(parent); self.setWindowTitle('中国語 / VRChat用語辞書'); self.resize(1050,640)
        layout=QVBoxLayout(self)
        note=QLabel('別名を | で区切って登録。中国語を含む翻訳時だけ適用します。\n'
          '種類:「用語」= 明確な専門用語、「文脈」= 文脈で使い分ける表現・スラング、「固有名詞」= 名前の表記。\n'
          'TranslateGemmaの辞書は専用テンプレートの指示部への独自拡張です。辞書オフで公式の標準形式に戻ります。')
        note.setWordWrap(True); layout.addWidget(note)
        self.table=QTableWidget(0,6); self.table.setHorizontalHeaderLabels(['有効','原語・別名','簡体字','繁体字','種類','使い方・文脈'])
        # This light editor must not inherit the main window's pale text color.
        self.table.setStyleSheet('''
            QTableWidget {background:#ffffff;color:#000000;gridline-color:#ddd3b5;
                selection-background-color:#fff2cc;selection-color:#000000;}
            QTableWidget::item {color:#000000;}
            QTableWidget::item:selected {background:#fff2cc;color:#000000;}
            QHeaderView {background:#fff9e8;color:#000000;}
            QHeaderView::section {background:#fff9e8;color:#000000;
                border:1px solid #ddd3b5;padding:6px;}
            QTableCornerButton::section {background:#fff9e8;border:1px solid #ddd3b5;}
            QLineEdit {background:#ffffff;color:#000000;border:1px solid #96804a;
                selection-background-color:#fff2cc;selection-color:#000000;}
        ''')
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.setColumnWidth(0,48); self.table.setColumnWidth(1,220); self.table.setColumnWidth(5,320)
        layout.addWidget(self.table)
        bar=QHBoxLayout(); layout.addLayout(bar)
        for title,action in [('行を追加',lambda:self.add_row()),('選択行を削除',self.remove),('初期辞書に戻す',self.reset),('保存',self.save),('閉じる',self.reject)]:
            button=QPushButton(title); button.clicked.connect(action); bar.addWidget(button)
        try: entries=load_entries()
        except (OSError,ValueError) as error:
            QMessageBox.warning(self,'辞書の読み込み',f'{error}\n元のファイルは保持しています。保存するまでは変更しません。'); entries=[]
        for entry in entries: self.add_row(entry)

    def add_row(self,entry=None):
        entry=entry or dict(enabled=True,source='',simplified='',traditional='',kind='文脈',note='')
        row=self.table.rowCount(); self.table.insertRow(row)
        check=QTableWidgetItem(); check.setFlags(Qt.ItemIsEnabled|Qt.ItemIsUserCheckable)
        check.setCheckState(Qt.Checked if entry.get('enabled',True) else Qt.Unchecked); self.table.setItem(row,0,check)
        for col,key in enumerate(('source','simplified','traditional','kind','note'),1):
            self.table.setItem(row,col,QTableWidgetItem(entry[key]))

    def remove(self):
        for row in sorted({i.row() for i in self.table.selectedIndexes()},reverse=True): self.table.removeRow(row)

    def reset(self):
        if QMessageBox.question(self,'辞書の初期化','編集中の辞書を初期内容に戻しますか？ 保存するまでは元のファイルは残ります。')!=QMessageBox.Yes: return
        self.table.setRowCount(0)
        for entry in defaults(): self.add_row(entry)

    def save(self):
        entries=[]
        for row in range(self.table.rowCount()):
            entry={'enabled':self.table.item(row,0).checkState()==Qt.Checked}
            for col,key in enumerate(('source','simplified','traditional','kind','note'),1): entry[key]=self.table.item(row,col).text().strip()
            entries.append(entry)
        try: save_entries(entries)
        except (OSError,ValueError) as error: QMessageBox.warning(self,'保存できません',str(error)); return
        self.accept()
