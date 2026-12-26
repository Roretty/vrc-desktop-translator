"""Qt settings for the local facade; inference is always owned by App.worker."""
from copy import deepcopy
import json
import secrets
import threading
import http.client
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication,QWidget,QVBoxLayout,QFormLayout,QHBoxLayout,QLabel,QPushButton,
    QLineEdit,QComboBox,QSpinBox,QPlainTextEdit,QGroupBox,QDialog,QDialogButtonBox,QTableWidget,QTableWidgetItem,QMessageBox,QInputDialog)
from .config import LANGUAGES,DATA_DIR
from .catalog import VARIANTS,FAMILIES
from .interface import Switch
from .profiles import ProfileStore,defaults
from .external_api import ApiServer


def choice(values,current):
    field=QComboBox()
    for key,label in values.items(): field.addItem(label,key)
    field.setCurrentIndex(max(0,field.findData(current))); return field


def number(value,low,high):
    field=QSpinBox(); field.setRange(low,high); field.setValue(value); return field


MODEL_CHOICES={'current':'現在のモデルを共有',**{key:f'{FAMILIES[v.family].split("（")[0]} / {v.quant}' for key,v in VARIANTS.items()}}


class ProfileDialog(QDialog):
    def __init__(self,profile,parent):
        super().__init__(parent); self.profile=deepcopy(profile); self.setWindowTitle('翻訳プロファイル'); self.resize(720,720)
        layout=QVBoxLayout(self); form=QFormLayout(); layout.addLayout(form)
        self.name=QLineEdit(profile['name']); form.addRow('名前',self.name)
        identity=QLabel(profile['id']); identity.setTextFormat(Qt.PlainText); form.addRow('公開モデルID',identity)
        self.source=choice({key:key for key in LANGUAGES},profile['source']); form.addRow('原文の言語',self.source)
        self.target=choice({key:key for key in LANGUAGES},profile['target']); form.addRow('翻訳先言語',self.target)
        self.model=choice(MODEL_CHOICES,profile['model']); form.addRow('翻訳モデル',self.model)
        self.tokens=number(profile['max_tokens'],16,512); form.addRow('最大トークン数',self.tokens)
        self.priority=choice({2:'外部チャット',3:'アイテム・UI',4:'バックグラウンド'},profile['priority']); form.addRow('優先度',self.priority)
        self.cache=Switch('キャッシュを使用',show_icon=False); self.cache.setChecked(profile['cache_enabled']); form.addRow(self.cache)
        self.ttl=number(profile['cache_ttl'],60,31536000); form.addRow('キャッシュの有効期限（秒）',self.ttl)
        self.names=Switch('固有名詞を保持',show_icon=False); self.names.setChecked(profile['preserve_names']); form.addRow(self.names)
        self.bilingual=Switch('辞書の訳語に英語を併記',show_icon=False); self.bilingual.setChecked(profile['bilingual']); form.addRow(self.bilingual)
        layout.addWidget(QLabel('翻訳の指示'))
        self.prompt=QPlainTextEdit(profile['prompt']); self.prompt.setMaximumHeight(110); layout.addWidget(self.prompt)
        layout.addWidget(QLabel('用語辞書（このプロファイルの言語方向に適用）'))
        self.table=QTableWidget(0,2); self.table.setHorizontalHeaderLabels(['原文・名前','訳語・保持する表記'])
        self.table.setStyleSheet('QTableWidget {background:white;color:black;selection-background-color:#fff2cc;selection-color:black;} QTableWidget::item {color:black;} QHeaderView::section {background:#fff9e8;color:black;padding:6px;border:1px solid #ddd3b5;} QLineEdit {background:white;color:black;}')
        self.table.horizontalHeader().setStretchLastSection(True); self.table.setColumnWidth(0,270); layout.addWidget(self.table)
        for item in profile['dictionary']: self.add_term(item['source'],item['target'])
        buttons=QHBoxLayout(); layout.addLayout(buttons)
        add=QPushButton('行を追加'); add.clicked.connect(lambda:self.add_term()); buttons.addWidget(add)
        remove=QPushButton('行を削除'); remove.clicked.connect(lambda:self.table.removeRow(self.table.currentRow())); buttons.addWidget(remove)
        done=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel); done.accepted.connect(self.save); done.rejected.connect(self.reject); layout.addWidget(done)
        from .theme import style_choices
        style_choices(self)
    def add_term(self,source='',target=''):
        row=self.table.rowCount(); self.table.insertRow(row)
        self.table.setItem(row,0,QTableWidgetItem(source)); self.table.setItem(row,1,QTableWidgetItem(target))
    def save(self):
        profile={**self.profile,'name':self.name.text(),'source':self.source.currentData(),'target':self.target.currentData(),
                 'model':self.model.currentData(),'max_tokens':self.tokens.value(),'priority':self.priority.currentData(),
                 'prompt':self.prompt.toPlainText(),'cache_enabled':self.cache.isChecked(),'cache_ttl':self.ttl.value(),
                 'preserve_names':self.names.isChecked(),'bilingual':self.bilingual.isChecked(),
                 'dictionary':[{'source':self.table.item(row,0).text() if self.table.item(row,0) else '',
                                'target':self.table.item(row,1).text() if self.table.item(row,1) else ''} for row in range(self.table.rowCount())]}
        try: ProfileStore(DATA_DIR/'profiles.json').save(profile)
        except (OSError,ValueError) as error: QMessageBox.warning(self,'保存できません',str(error)); return
        self.accept()


class ApiPage(QWidget):
    def __init__(self,app):
        super().__init__(); self.app=app; self.server=None; self.stopping=False; self.autostart_attempted=False; self.fields={}
        layout=QVBoxLayout(self); group=QGroupBox('外部アプリケーションと翻訳エンジンを共有'); form=QFormLayout(group); layout.addWidget(group)
        for key,label in [('api_enabled','翻訳APIを有効化'),('api_autostart','アプリ起動時にAPIを開始'),('api_allow_lan','LAN公開を許可')]:
            field=Switch(label,show_icon=False); field.setChecked(getattr(app.config,key)); self.fields[key]=field; form.addRow(field)
        self.fields['api_enabled'].toggled.connect(lambda enabled:self.stop_server() if not enabled else None)
        for key,label in [('api_host','バインドアドレス'),('api_key','APIキー')]:
            field=QLineEdit(getattr(app.config,key)); self.fields[key]=field; form.addRow(label,field)
            if key=='api_key': field.setEchoMode(QLineEdit.Password)
        self.generate=QPushButton('APIキーを作成'); self.generate.clicked.connect(lambda:self.fields['api_key'].setText(secrets.token_urlsafe(32))); form.addRow(self.generate)
        for key,label,low,high in [('api_port','ポート番号',1024,65535),('api_concurrency','同時リクエスト数',1,16),
            ('api_queue_size','待機リクエスト上限',8,256),('api_timeout','タイムアウト（秒）',2,180),
            ('api_max_chars','入力文字数の上限',64,32000),('api_max_bytes','リクエスト容量上限（バイト）',1024,1048576)]:
            field=number(getattr(app.config,key),low,high); self.fields[key]=field; form.addRow(label,field)
        self.fields['api_model']=choice(MODEL_CHOICES,app.config.api_model); form.addRow('使用モデル',self.fields['api_model'])
        self.profile=QComboBox(); self.fields['api_profile']=self.profile; self.reload_profiles(); form.addRow('標準プロファイル',self.profile)
        edit=QPushButton('プロファイル・用語辞書を編集'); edit.clicked.connect(self.edit_profile); form.addRow(edit)
        add=QPushButton('プロファイルを追加'); add.clicked.connect(self.add_profile); form.addRow(add)
        note=QLabel('同じモデルをVRChatと共用します。API専用で開始した場合は音声を取り込みません。\nLAN公開にはAPIキーが必要です。設定を変更した場合はAPIを停止してから開始してください。')
        note.setWordWrap(True); form.addRow(note)
        row=QHBoxLayout(); layout.addLayout(row)
        self.start=QPushButton('APIを開始'); self.start.clicked.connect(self.start_server); row.addWidget(self.start)
        self.stop=QPushButton('APIを停止'); self.stop.clicked.connect(self.stop_server); row.addWidget(self.stop)
        self.url=QLineEdit('http://127.0.0.1:8765/v1'); self.url.setReadOnly(True); layout.addWidget(self.url)
        copy=QPushButton('接続先URLをコピー'); copy.clicked.connect(lambda:QApplication.clipboard().setText(self.url.text())); layout.addWidget(copy)
        self.status=QLabel('停止中'); self.status.setTextFormat(Qt.PlainText); self.status.setWordWrap(True); layout.addWidget(self.status)
        cache_group=QGroupBox('翻訳キャッシュ'); cache=QFormLayout(cache_group); layout.addWidget(cache_group)
        field=Switch('メモリ・永続キャッシュを使用',show_icon=False); field.setChecked(app.config.api_cache_enabled); self.fields['api_cache_enabled']=field; cache.addRow(field)
        for key,label,low,high in [('api_cache_mb','保存容量上限（MB）',1,2048),('api_cache_ttl','有効期限（秒）',60,31536000)]:
            field=number(getattr(app.config,key),low,high); self.fields[key]=field; cache.addRow(label,field)
        clear=QPushButton('キャッシュを消去'); clear.clicked.connect(self.clear_cache); cache.addRow(clear)
        logging=Switch('APIの原文・訳文をログに保存',show_icon=False); logging.setChecked(app.config.api_log_text); self.fields['api_log_text']=logging; cache.addRow(logging)
        test=QGroupBox('テスト翻訳'); test_form=QFormLayout(test); layout.addWidget(test)
        self.text=QLineEdit('Talk to George'); test_form.addRow('原文',self.text)
        self.test_button=QPushButton('API経由で翻訳'); self.test_button.clicked.connect(self.test); test_form.addRow(self.test_button)
        self.result=QPlainTextEdit(); self.result.setReadOnly(True); self.result.setMaximumHeight(120); test_form.addRow(self.result)
        # Keep start/stop, connection URL and status visible before the long form.
        layout.removeWidget(group); layout.insertWidget(4,group)
        layout.addStretch(); self.refresh()

    def reload_profiles(self):
        current=self.profile.currentData() or self.app.config.api_profile
        self.profile.clear()
        try: profiles=ProfileStore(DATA_DIR/'profiles.json').load()
        except (OSError,ValueError): profiles=defaults()
        for key,p in profiles.items(): self.profile.addItem(p['name']+' / '+key,key)
        self.profile.setCurrentIndex(max(0,self.profile.findData(current)))

    def read_into(self,config):
        for key,field in self.fields.items():
            value=field.isChecked() if isinstance(field,Switch) else field.currentData() if isinstance(field,QComboBox) else field.value() if isinstance(field,QSpinBox) else field.text()
            setattr(config,key,value)

    def edit_profile(self):
        try:
            profiles=ProfileStore(DATA_DIR/'profiles.json').load(); dialog=ProfileDialog(profiles[self.profile.currentData()],self)
            if dialog.exec(): self.reload_profiles()
        except (OSError,ValueError,KeyError) as error: QMessageBox.warning(self,'プロファイル',str(error))
    def add_profile(self):
        identity,ok=QInputDialog.getText(self,'プロファイルを追加','公開モデルID（英小文字・数字・ハイフン）')
        if not ok: return
        try:
            store=ProfileStore(DATA_DIR/'profiles.json'); profiles=store.load()
            if identity in profiles: raise ValueError('同じIDが登録されています。')
            profile=deepcopy(profiles['general']); profile.update(id=identity,name=identity)
            from .profiles import validate
            validate(profile)
            if ProfileDialog(profile,self).exec(): self.reload_profiles(); self.profile.setCurrentIndex(self.profile.findData(identity))
        except (OSError,ValueError) as error: QMessageBox.warning(self,'プロファイル',str(error))

    def start_server(self):
        if self.server or self.stopping: return
        try:
            if self.app.detecting: raise ValueError('PC構成の検出が終わってから開始してください。')
            self.fields['api_enabled'].setChecked(True)
            config=self.app._read_config()
            if not config.api_enabled: raise ValueError('「翻訳APIを有効化」をオンにしてください。')
            config.save(); self.app.config=config
            self.server=ApiServer(config,self.app.broker,DATA_DIR)
            self.app.broker.limit=config.api_queue_size
            if self.app.state=='idle': self.app._start(api_only=True)
        except Exception as error: QMessageBox.warning(self,'APIを開始できません',str(error))
        self.refresh()

    def stop_server(self):
        if not self.server or self.stopping: return
        server,self.server=self.server,None; self.stopping=True
        def stop():
            try: server.close()
            finally: self.app.events.put(('api_stopped',None))
        threading.Thread(target=stop,daemon=True,name='stop-api').start()
        if self.app.state not in ('idle','stopping') and self.app.api_only: self.app._stop()
        self.refresh()

    def refresh(self):
        self.start.setEnabled(self.server is None and not self.stopping); self.stop.setEnabled(self.server is not None)
        for key,field in self.fields.items():
            if key not in ('api_enabled','api_autostart'): field.setEnabled(self.server is None and not self.stopping)
        self.generate.setEnabled(self.server is None and not self.stopping)
        if not self.server:
            self.status.setText('停止中' if not self.stopping else '停止中…'); return
        service=self.server.service; s=service.snapshot(); config=service.config
        host='127.0.0.1' if config.api_host=='0.0.0.0' else config.api_host
        self.url.setText(f'http://{host}:{self.server.port}/v1')
        self.status.setText(f"API: 稼働中 / エンジン: {'準備完了' if s['ready'] else '停止・ロード中'}\n"
            f"ロード中のモデル：{s['model'] or '—'}\n処理中：{s['active']} / キュー待機：{s['queued']} / 外部リクエスト：{s['requests']}\n"
            f"累計受付：{s['total']} / 翻訳完了：{s['completed']} / キャッシュヒット率：{s['cache_hit_rate']:.1%}\n"
            f"平均翻訳時間：{s['average_seconds']:.2f}秒 / エラー：{s['last_error'] or 'なし'}")

    def clear_cache(self):
        self.result.setPlainText('キャッシュを消去中…')
        def clear():
            from .translation_cache import TranslationCache
            try:
                TranslationCache(DATA_DIR/'translation-cache.sqlite3').clear(); text='キャッシュを消去しました。'
            except Exception: text='キャッシュを消去できません。翻訳を停止して再試行してください。'
            self.app.events.put(('api_test',text))
        threading.Thread(target=clear,daemon=True).start()

    def test(self):
        if not self.server: self.result.setPlainText('先にAPIを開始してください。'); return
        config=self.server.service.config; host='127.0.0.1' if config.api_host=='0.0.0.0' else config.api_host
        body={'model':self.profile.currentData(),'text':self.text.text()}; port=self.server.port
        self.result.setPlainText('翻訳中…')
        def request():
            connection=http.client.HTTPConnection(host,port,timeout=config.api_timeout+2)
            try:
                connection.request('POST','/v1/translate',json.dumps(body).encode(),{'Content-Type':'application/json','Authorization':'Bearer '+config.api_key})
                response=connection.getresponse(); value=json.loads(response.read())
                text=value.get('translation') or value.get('error',{}).get('message','応答を確認できません。')
            except Exception: text='APIへ接続できません。エンジンとAPIの状態を確認してください。'
            finally: connection.close()
            self.app.events.put(('api_test',text))
        threading.Thread(target=request,daemon=True).start()
