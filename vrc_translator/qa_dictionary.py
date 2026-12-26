"""Isolated dictionary appearance check; no audio, AI, or OSC is started."""
import json
import os
from PySide6.QtCore import QTimer
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QLineEdit
from .config import DATA_DIR
from .dictionary import defaults, load_entries, save_entries
from .dictionary_ui import DictionaryDialog


def run(app):
    if not os.environ.get('VRC_TRANSLATOR_DATA') or 'qa-dictionary' not in str(DATA_DIR):
        raise RuntimeError('Explicit isolated qa-dictionary data directory required')
    entries=defaults(); save_entries(entries)
    dialog=DictionaryDialog(); dialog.show()
    report={}

    def check():
        try:
            app.processEvents()
            table=dialog.table
            assert table.palette().color(QPalette.Text).name()=='#000000'
            assert table.palette().color(QPalette.Base).name()=='#ffffff'
            for header in (table.horizontalHeader(),table.verticalHeader()):
                assert header.palette().color(QPalette.WindowText).name()=='#000000'
            dialog.grab().save(str(DATA_DIR/'dictionary.png'))
            table.setCurrentCell(0,1); table.selectRow(0); app.processEvents()
            assert table.palette().color(QPalette.HighlightedText).name()=='#000000'
            dialog.grab().save(str(DATA_DIR/'selected.png'))
            table.editItem(table.item(0,1)); app.processEvents()
            editor=table.findChild(QLineEdit)
            assert editor and editor.palette().color(QPalette.Text).name()=='#000000'
            dialog.grab().save(str(DATA_DIR/'editing.png'))
            editor.clearFocus(); app.processEvents()
            dialog.save()
            assert load_entries()==entries
            report.update(success=True,rows=table.rowCount(),text_color='#000000',saved_unchanged=True)
        except Exception:
            import traceback
            report.update(success=False,error=traceback.format_exc())
        finally:
            (DATA_DIR/'dictionary-ui.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            dialog.close(); app.quit()

    QTimer.singleShot(300,check)
    return app.exec()
