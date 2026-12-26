"""Editable Chinese VRC terms; context hints are never blind replacements."""
import json
import re
from .config import DATA_DIR

DEFAULT_ENTRIES = [
    ('ワールド|World', '世界', '世界', '用語', 'VRChat virtual world; keep world titles unchanged.'),
    ('インスタンス|Instance', '房间', '房間', '用語', 'A VRChat instance, not a programming instance.'),
    ('フレプラ|Friends+', 'Friends+', 'Friends+', '用語', 'Access type; keep the English name.'),
    ('インバイト|Invite', '邀请', '邀請', '文脈', 'Invitation; keep Invite+ access type unchanged.'),
    ('ジョイン|Join', '加入房间', '加入房間', '文脈', 'Join an instance or go to a friend in VRChat.'),
    ('フレンドのところ|フレンドの所|朋友家', '朋友那边', '朋友那邊', '文脈', 'A friend in VRChat, not a real house.'),
    ('落ちる|落ちた|落ちて|落ちちゃ|落ちます', '下线／掉线／闪退', '下線／斷線／閃退', '文脈', 'Logging off=下线, lost connection=掉线, app crash=闪退. Actual physical fall still means fall.'),
    ('重い|重く|ラグい|ラグ', '卡', '卡', '文脈', 'VRChat游戏运行不流畅，通常指卡顿，不是重量。明确提到实体重量时才按重量翻译。'),
    ('カクつ|かくつ|フレーム|FPS', '掉帧', '掉幀', '文脈', 'Frame drops/stuttering, do not invent network issues.'),
    ('アバター|Avatar', '模型', '模型', '用語', 'VRChat avatar; avatar/product names remain unchanged.'),
    ('ミュート|mute', '静音', '靜音', '用語', 'Microphone muted.'),
    ('ワールド巡り', '逛世界', '逛世界', '用語', 'Visit VRChat worlds.'),
    ('初見|初心者', '萌新', '新手', '文脈', 'Newcomer to the game, not first sight in every context.'),
    ('草|www|笑った|ウケる', '哈哈／笑死', '哈哈／笑死', '文脈', 'Laughter slang only. Never translate 草原 as laughter. Do not add stronger emotion.'),
    ('てぇてぇ|尊い', '好甜／太可爱了', '好甜／太可愛了', '文脈', 'Affectionate internet reaction when context fits, not literal sacredness.'),
    ('貼貼|てえてえ', '贴贴', '貼貼', '文脈', 'Affectionate closeness; do not add romance if unspecified.'),
    ('了解|りょ|おっけー', '好／收到', '好／收到', '文脈', 'Casual acknowledgement, not military style.'),
    ('鯖落ち|サーバー落ち', '服务器崩了', '伺服器掛了', '用語', 'Server outage, not the speaker logging off.'),
    ('フルトラ', '全身追踪', '全身追蹤', '用語', 'Full body tracking / FBT.'),
    ('デスクトップ勢', '桌面玩家', '桌面玩家', '用語', 'Desktop-mode user.'),
]

def defaults():
    return [dict(enabled=True, source=a, simplified=b, traditional=c, kind=d, note=e)
            for a,b,c,d,e in DEFAULT_ENTRIES]

def load_entries():
    try:
        entries = json.loads((DATA_DIR / 'dictionary.json').read_text(encoding='utf-8'))
        validate(entries)
        return entries
    except FileNotFoundError:
        return defaults()

def validate(entries):
    if not isinstance(entries, list) or len(entries) > 300: raise ValueError('辞書は最大300行です。')
    for entry in entries:
        if not isinstance(entry, dict): raise ValueError('辞書の形式が不正です。')
        for key in ('source','simplified','traditional','kind','note'):
            if not isinstance(entry.get(key),str) or len(entry[key]) > 400:
                raise ValueError('辞書の各セルは400文字までです。')
        if not entry['source'].strip() or not entry['simplified'].strip():
            raise ValueError('原語と簡体字は空にできません。')
        if entry['kind'] not in ('用語','文脈','固有名詞'): raise ValueError('種類は 用語 / 文脈 / 固有名詞 です。')

def save_entries(entries):
    validate(entries); DATA_DIR.mkdir(parents=True,exist_ok=True)
    path=DATA_DIR/'dictionary.json'; temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(entries,ensure_ascii=False,indent=2),encoding='utf-8'); temp.replace(path)

def pattern(alias):
    escaped = re.escape(alias.strip())
    if re.fullmatch(r'[\x00-\x7f]+',alias): return rf'(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])'
    if alias in ('草','りょ'): return rf'(?<!\w){escaped}(?!\w)'
    return escaped

def matches(text,source,target,enabled=True):
    if not enabled or not ('中国語' in source or '中国語' in target): return []
    result=[]
    for entry in load_entries():
        if not entry.get('enabled',True): continue
        aliases=entry['source'].split('|')
        if '中国語' in source:
            aliases += re.split(r'[／/|]',entry['simplified']+'／'+entry['traditional'])
        if any(a.strip() and re.search(pattern(a),text,re.IGNORECASE) for a in aliases): result.append(entry)
    return result[:16]

def hints(text,source,target,enabled=True):
    field='traditional' if '繁体字' in target else 'simplified'
    result=[]
    for e in matches(text,source,target,enabled):
        if '中国語' in source and '中国語' not in target:
            # Reverse the dictionary for incoming Chinese. A Japanese -> Chinese
            # instruction here made models retain 卡 and 房间 in Japanese output.
            chinese=e['traditional'] if '繁体字' in source else e['simplified']
            description=f"Chinese {chinese} means Japanese {e['source'].split('|')[0]}"
            result.append(f"{description} ({e['note']}); render this meaning in the target language.")
        else:
            result.append(f"{e['source']} => {e[field] or e['simplified']} ({e['note']})")
    return '\n'.join(result)

def hy_hints(text,source,target,enabled=True):
    """Tencent's documented terminology syntax, one term per line."""
    field='traditional' if '繁体字' in target else 'simplified'
    result=[]
    for entry in matches(text,source,target,enabled):
        if '中国語' in source and '中国語' not in target:
            if target=='日本語':
                chinese=entry['traditional'] if '繁体字' in source else entry['simplified']
                for alias in re.split(r'[／/|]',chinese):
                    if alias.strip() and re.search(pattern(alias),text,re.I):
                        result.append(f"{alias} translates to {entry['source'].split('|')[0]}")
            continue
        for alias in entry['source'].split('|'):
            if alias:
                result.append(f"{alias} translates to {entry[field] or entry['simplified']}")
    return '\n'.join(result)

def legacy_context(source,target,enabled=True):
    if not enabled or not ('中国語' in source or '中国語' in target): return ''
    from .glossary import DEFAULT_GLOSSARY
    try: text=(DATA_DIR/'glossary.txt').read_text(encoding='utf-8')
    except OSError: return ''
    return text[:1500] if text.strip()!=DEFAULT_GLOSSARY.strip() else ''

def protect_gemma(text,source,target,enabled=True):
    """Gemma's official template accepts text only, not arbitrary system instructions.

    Mask unambiguous registered terms; contextual/slang hints are deliberately not
    substituted. Reject damaged markers rather than silently publishing them.
    """
    mapping={}
    if '中国語' not in target: return text,mapping
    field='traditional' if '繁体字' in target else 'simplified'
    selected=[e for e in matches(text,source,target,enabled) if e['kind'] != '文脈']
    pairs=sorted(((a,e) for e in selected for a in e['source'].split('|') if a.strip()), key=lambda p:len(p[0]),reverse=True)
    for alias,entry in pairs:
        def replace(match):
            token=f'VRCNAME{len(mapping)}X'
            if token in text: raise ValueError('入力が辞書の予約マーカーと重複しています。')
            mapping[token]=entry[field] or entry['simplified']
            return token
        text=re.sub(pattern(alias),replace,text,flags=re.IGNORECASE)
    return text,mapping

def restore_terms(text,mapping):
    for marker,value in mapping.items():
        if text.count(marker)!=1: raise ValueError('モデルが辞書用語を保持できませんでした。辞書をオフにするかHy-MT2を試してください。')
        text=text.replace(marker,value)
    if re.search(r'VRCNAME\d+X',text): raise ValueError('未解決の辞書マーカーがあるため送信しません。')
    return text
