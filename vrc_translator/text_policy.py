"""Protect game structures around, rather than by trusting, an LLM.

Each non-empty line/JSON string is a separate schedulable inference unit. Damaged
markers fail closed and are never cached or returned as successful translations.
"""
from collections import Counter
import json
import re

FORMAT=r'§[0-9a-fk-orx]'
TOKENS=re.compile(r'https?://[^\s<>"\]]+|`[^`]+`|\[\[/?CGT_\d+\]\]|\ue000\d+\ue001|__AT_[A-Za-z0-9_]+__|%[A-Za-z_]+%|'
    r'\$?\{[^{}\n]+\}|%(?:\d+\$)?[-+#0 ]*(?:\d+|\*)?(?:\.(?:\d+|\*))?[A-Za-z%]|'
    r'§[0-9a-fk-orx]|</?[A-Za-z][^<>\n]*>|\\[nrt]|(?<![\w])[-+]?\d+(?:[,.]\d+)*(?:%|[kmb])?(?![\w])|[ \t]{2,}',re.I)
OPAQUE_KEYS={'color','font','translate','keybind','selector','insertion','action','id','type','nbt','storage','entity','block'}


def skip(text):
    plain=re.sub(FORMAT,'',text,flags=re.I).strip()
    if not plain or not any(c.isalpha() for c in plain): return True
    if re.fullmatch(r'https?://\S+|[a-z0-9_.-]+:[a-z0-9_./-]+',plain,re.I): return True
    # A command without an explicit quoted boundary can have arbitrary arguments;
    # retaining that line is safer than guessing where its arguments end.
    return bool(re.search(r'(?:^|\s)/[A-Za-z][\w:-]*(?:\s|$)',plain))


def term_value(item,profile):
    value=item['target']
    if profile.get('bilingual') and value.casefold()!=item['source'].casefold(): value+=f" [{item['source']}]"
    return value


def exact_translation(text,source,target,profile):
    if source!='英語' or target!='日本語' or source!=profile['source'] or target!=profile['target']: return None
    for item in profile['dictionary']:
        if text.casefold()==item['source'].casefold(): return term_value(item,profile)
    if profile['id']!='hypixel-skyblock': return None
    # Small, explicit quest grammar; other text still goes through the shared LLM.
    match=re.fullmatch(r'(Talk to|Summon) ([A-Z][A-Za-z0-9_ -]{0,60})',text)
    if match:
        name=match[2]
        item=next((v for v in profile['dictionary'] if v['source'].casefold()==name.casefold()),None)
        if item: name=term_value(item,profile)
        return name+('に話しかける' if match[1]=='Talk to' else 'を召喚する')
    match=re.fullmatch(r'Reach Checkpoint (\d+)',text)
    if match: return f'第{match[1]}チェックポイントに到達する'
    match=re.fullmatch(r'Mine ([\d,]+) (.+)',text)
    if match:
        item=next((v for v in profile['dictionary'] if v['source'].casefold()==match[2].casefold()),None)
        if item: return f'{term_value(item,profile)}を{match[1]}個採掘する'
    return None


class ProtectedText:
    def __init__(self,text,source,target,profile):
        # Stable, short markers let numeric variants reuse a validated template.
        # Keep the prefix absent from source text so literal user text cannot
        # masquerade as one of our placeholders.
        self.prefix='VRCEXT'
        while self.prefix in text: self.prefix+='Z'
        self.mapping={}; self.structural=[]
        def store(value,structural=True):
            token=self.prefix+str(len(self.mapping))+'X'; self.mapping[token]=value
            if structural: self.structural.append(token)
            return token
        masked=TOKENS.sub(lambda m:store(m[0]),text)
        # Avoid substituting inside already protected URL/format markers.
        pairs=[]
        if source!=target:
            for item in profile['dictionary']:
                # Registered translations are target-language terms; do not apply
                # an English->Japanese dictionary to another requested language.
                if source==profile['source'] and target==profile['target']:
                    pairs.append((item['source'],term_value(item,profile)))
        if profile.get('preserve_names'):
            pairs.extend((n,n) for n in re.findall(r'(?<=Talk to )[A-Z][\w-]*|(?<=Summon )[A-Z][\w-]*',text))
        for original,value in sorted(pairs,key=lambda p:len(p[0]),reverse=True):
            if not original: continue
            pattern=re.compile(r'(?<![\w])'+re.escape(original)+r'(?![\w])',re.I)
            masked=pattern.sub(lambda m:store(value,False),masked)
        self.text=masked

    def restore(self,text):
        markers=re.findall(re.escape(self.prefix)+r'\d+X',text)
        if Counter(markers)!=Counter(self.mapping.keys()): raise ValueError('翻訳で保護文字が欠落・重複しました。結果は返していません。')
        if [m for m in markers if m in self.structural]!=self.structural:
            raise ValueError('装飾・プレースホルダーの順序が変わったため結果を返しません。')
        for token,value in self.mapping.items(): text=text.replace(token,value)
        if self.prefix in text: raise ValueError('保護文字の復元に失敗しました。')
        return text


def translate_structure(text,source,target,profile,infer,check=lambda:None,lookup=None,remember=None):
    """infer(masked_text) must enqueue just one GPU unit, not a whole document."""
    def line(value):
        check()
        if source==target or skip(value): return value
        prefix=re.match(r'^[ \t]*',value)[0]; suffix=re.search(r'[ \t]*$',value)[0]
        body=value[len(prefix):len(value)-len(suffix) if suffix else None]
        exact=exact_translation(body,source,target,profile)
        if exact is not None: return prefix+exact+suffix
        protected=ProtectedText(body,source,target,profile)
        remainder=re.sub(re.escape(protected.prefix)+r'\d+X','',protected.text)
        if skip(remainder):
            result=protected.text
            return prefix+protected.restore(result)+suffix
        cached=lookup(protected.text) if lookup else None
        if cached is not None:
            try: return prefix+protected.restore(cached)+suffix
            except ValueError: pass
        result=infer(protected.text)
        restored=protected.restore(result)
        # Never store an LLM result until its markers have been validated.
        if remember: remember(protected.text,result)
        return prefix+restored+suffix

    def plain(value):
        result=[]
        for part in value.splitlines(keepends=True):
            ending='\r\n' if part.endswith('\r\n') else part[-1:] if part.endswith(('\n','\r')) else ''
            result.append(line(part[:-len(ending)] if ending else part)+ending)
        return ''.join(result)

    stripped=text.lstrip()
    if stripped.startswith(('{','[')):
        try: data=json.loads(text)
        except (ValueError,RecursionError): return plain(text)
        if isinstance(data,(dict,list)):
            def visit(value,depth=0):
                check()
                if depth>32: raise ValueError('JSONの階層が深すぎます。')
                if isinstance(value,dict):
                    return {key:(item if key in OPAQUE_KEYS or key=='clickEvent' else visit(item,depth+1)) for key,item in value.items()}
                if isinstance(value,list): return [visit(item,depth+1) for item in value]
                return plain(value) if isinstance(value,str) else value
            return json.dumps(visit(data),ensure_ascii=False,separators=(',',':'))
    return plain(text)
