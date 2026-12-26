"""Translation-only Chat Completions adapter, including verified MC mod envelopes."""
import re
from copy import deepcopy
from .catalog import VARIANTS
from .config import LANGUAGES
from .shared_queue import ServiceError


def language(value):
    if not isinstance(value,str): raise ServiceError('言語は文字列で指定してください。',400,'invalid_language')
    if value in LANGUAGES: return value
    code=value.strip().lower().replace('_','-')
    aliases={'japanese':'日本語','english':'英語','chinese':'中国語（簡体字）','simplified chinese':'中国語（簡体字）',
             'traditional chinese':'中国語（繁体字）','ja-jp':'日本語','jp':'日本語','zh-cn':'中国語（簡体字）',
             'zh-hans':'中国語（簡体字）','zh-tw':'中国語（繁体字）','zh-hant':'中国語（繁体字）'}
    if code in aliases: return aliases[code]
    for name,(short,english) in LANGUAGES.items():
        if code==short or code==english.lower() or (code.startswith(short+'-') and short!='zh'): return name
    raise ServiceError('対応する言語コードを指定してください。',400,'invalid_language')


def instruction_languages(instructions):
    target=None; source=None
    # AllTranslator's default includes the exact Minecraft locale code.
    patterns=[r"locale code\s*['\"]([^'\"]+)['\"]",r'Translate (?:the following Minecraft chat message|the user\'s message) into ([^.\n]+)\.',
              r'(?:target language|translate (?:the following text )?into)\s*[:=]?\s*([\w\-\u3000-\u9fff]+)']
    for pattern in patterns:
        match=re.search(pattern,instructions,re.I)
        if match:
            try: target=language(match[1].strip()); break
            except ServiceError: pass
    match=re.search(r'Source language hint:\s*([^\n.]+)',instructions,re.I)
    if match:
        try: source=language(match[1].strip())
        except ServiceError: pass
    return source,target


def parse(body,profiles,config,active,chat=False):
    if not isinstance(body,dict): raise ServiceError('JSONオブジェクトが必要です。',400,'invalid_request')
    for key in ('model','profile'):
        if key in body and (not isinstance(body[key],str) or len(body[key])>100):
            raise ServiceError('model・profileは100文字以内の文字列です。',400,'invalid_model')
    if 'stream' in body and not isinstance(body['stream'],bool): raise ServiceError('streamはtrueまたはfalseです。',400,'invalid_stream')
    if not active: raise ServiceError('アプリの翻訳エンジンを開始してください。')
    requested=body.get('model') or config.api_profile
    profile_id=body.get('profile') or (requested if requested in profiles else config.api_profile)
    if profile_id not in profiles: raise ServiceError('未知の翻訳プロファイルです。',400,'invalid_profile')
    profile=deepcopy(profiles[profile_id]); expected=profile['model']
    family=VARIANTS[active].family
    if expected not in ('current',active,family): raise ServiceError('プロファイルのモデルをGUIでロードするか「現在のモデルを共有」を選んでください。',409,'model_not_loaded')
    if requested not in (*profiles,'current',active,family):
        raise ServiceError('指定モデルはロードされていません。GET /v1/modelsを確認してください。',409,'model_not_loaded')
    if config.api_model not in ('current',active,family):
        raise ServiceError('APIに指定したモデルと共有エンジンが一致しません。',409,'model_not_loaded')
    source=profile['source']; target=profile['target']; text=body.get('text'); instructions=''; chatglot=False
    if chat:
        if body.get('tools') or body.get('functions') or body.get('n',1)!=1:
            raise ServiceError('このAPIは翻訳専用です。tools・複数候補は使用できません。',400,'unsupported_parameter')
        messages=body.get('messages')
        if not isinstance(messages,list) or not 1<=len(messages)<=64: raise ServiceError('messagesは1〜64件です。',400,'invalid_messages')
        users=[]; size=0
        for message in messages:
            if not isinstance(message,dict) or message.get('role') not in ('system','developer','user','assistant'):
                raise ServiceError('messagesのroleが不正です。',400,'invalid_messages')
            content=message.get('content','')
            if isinstance(content,list):
                if any(not isinstance(p,dict) or p.get('type')!='text' or not isinstance(p.get('text'),str) for p in content):
                    raise ServiceError('テキスト以外のcontentは使用できません。',400,'unsupported_content')
                content='\n'.join(p['text'] for p in content)
            if not isinstance(content,str): raise ServiceError('contentは文字列です。',400,'invalid_messages')
            size+=len(content)
            if message['role']=='user': users.append(content)
            elif message['role'] in ('system','developer'): instructions+='\n'+content
        if size>config.api_max_chars: raise ServiceError('入力文字数の上限を超えています。',413,'input_too_large')
        if not users: raise ServiceError('翻訳するuserメッセージが必要です。',400,'invalid_messages')
        # Chat endpoints translate the last user turn, not the instruction history.
        text=users[-1]
        if text.startswith('Translate the following Minecraft chat message into ') and '\n\nMessage:\n' in text:
            prefix,text=text.split('\n\nMessage:\n',1); instructions+='\n'+prefix; chatglot=True
        hinted_source,hinted_target=instruction_languages(instructions)
        source=hinted_source or source; target=hinted_target or target
    if not isinstance(text,str) or len(text)>config.api_max_chars:
        raise ServiceError('textは文字列で、入力文字数上限以内にしてください。',413,'input_too_large')
    try: text.encode('utf-8')
    except UnicodeError: raise ServiceError('入力に不正なUnicode文字があります。',400,'invalid_unicode')
    for field,alias in [('source_language','source'),('target_language','target')]:
        value=body.get(field,body.get(alias))
        if value is not None:
            if field=='source_language': source=language(value)
            else: target=language(value)
    tokens=body.get('max_completion_tokens',body.get('max_tokens',profile['max_tokens']))
    if not isinstance(tokens,int) or isinstance(tokens,bool) or tokens<1: raise ServiceError('max_tokensは正の整数です。',400,'invalid_tokens')
    profile['max_tokens']=min(tokens,profile['max_tokens'],config.max_output_tokens,512)
    priority=body.get('priority',2 if chatglot else profile['priority'])
    kind=body.get('kind')
    if kind in ('chat','ui','background'): priority={'chat':2,'ui':3,'background':4}[kind]
    if not isinstance(priority,int) or isinstance(priority,bool) or priority not in (2,3,4): raise ServiceError('外部APIの優先度は2〜4です。',400,'invalid_priority')
    timeout=body.get('timeout',config.api_timeout)
    if not isinstance(timeout,(int,float)) or isinstance(timeout,bool) or not 1<=timeout<=config.api_timeout:
        raise ServiceError('timeoutは1秒以上、API設定の上限以内にしてください。',400,'invalid_timeout')
    return dict(text=text,source=source,target=target,model=active,profile=profile,priority=priority,timeout=timeout)
