"""Conservative sentence hints and bounded, per-input ASR snapshot buffering.

No extra model is loaded. A punctuation/ending hint is never an assurance of a
semantic sentence boundary. Silence and the capture time cap always take priority.
"""
import re


def sentence_complete(text, language):
    text=text.strip().rstrip('\"\'”’」』）)]} ').strip()
    if not text: return False
    if text.endswith(('?', '？', '!', '！')): return True
    punctuation=text.endswith(('.', '。'))
    stem=text.rstrip('.,，、。…:：;； ').strip()
    if language=='日本語':
        if stem in ('こんにちは','こんばんは','おはよう','ありがとう','どうも','はい','いいえ','うん','なるほど','了解'):
            return True
        if re.search(r'(?:待って|見て|聞いて|教えて|助けて|やめて|止めて|来て|見せて|行って)$',stem):
            return True
        if re.search(r'(?:けれども?|けど|ので|のに|ながら|たり|とか|ために|について|という|そして|それから|例えば|えっと|あの|[をがはとのでて])$',stem):
            return False
        return punctuation or bool(re.search(r'(?:です|ます|でした|ました|ません|ない|だろ|でしょ|かな|かも|けどさ|ね|よ|た|る|い|う)$',stem))
    if language.startswith('中国語'):
        if re.search(r'(?:因为|因為|所以|但是|可是|如果|虽然|雖然|还有|還有|比如|例如|然后|然後|或者|[把被和跟在想要去])$',stem):
            return False
        return punctuation or bool(re.search(r'(?:[吗嗎呢吧啊呀啦了哦喔]|你好|好的|没事|沒事|没关系|沒關係)$',stem))
    if language=='英語':
        if re.search(r'\b(?:and|or|but|because|although|if|when|while|so|to|of|for|with|at|from|the|a|an|my|your|our|their|is|are|was|were|would|could|should)\s*$',stem,re.I):
            return False
        if re.search(r'\b(?:Mr|Mrs|Ms|Dr|Prof|St|vs|etc|e\.g|i\.e)\.$',text,re.I):
            return False
    return punctuation


class SentenceBuffer:
    """Only uncommitted audio is recognized; emitted samples are never replayed.

    Capture sends cumulative snapshots with an input-local segment ID. Retaining
    audio instead of joining ASR fragments allows the recognizer to reconsider a
    word cut by a probe. The deadline covers a missing final packet (e.g. overload).
    """
    def __init__(self,max_seconds):
        self.max_seconds=max_seconds
        self.reset()

    def reset(self):
        self.segment_id=None; self.consumed=0; self.end=0; self.rate=None
        self.pending=None; self.deadline=None; self.finalized=False

    def flush(self):
        result=self.pending
        self.pending=None; self.deadline=None; self.consumed=self.end
        return [result] if result and result.text else []

    def due(self,now):
        return self.flush() if self.deadline is not None and now>=self.deadline else []

    def push(self,audio,rate,segment_id,final,timestamp,recognize,voice_end=None):
        results=[]
        if segment_id!=self.segment_id:
            results.extend(self.flush()); self.reset(); self.segment_id=segment_id; self.rate=rate
        if self.finalized: return results
        if rate!=self.rate: raise ValueError('音声のサンプルレートが変わりました。停止して再開してください。')
        if len(audio)<self.end: return results  # Ignore an older snapshot.
        if len(audio)>self.end and (voice_end is None or voice_end>self.consumed):
            self.end=len(audio)
            result=recognize(audio[self.consumed:],rate)
            if result.text:
                self.pending=result
            else:
                result=None
        else:
            self.end=len(audio)
            result=self.pending
        # Deadline is the original capture cap plus one capture/queue tick, not
        # another full timeout on every probe. It cannot grow with repeated input.
        remaining=max(0,self.max_seconds-len(audio)/rate)
        candidate_deadline=timestamp+remaining+.25
        self.deadline=min(self.deadline,candidate_deadline) if self.deadline is not None else candidate_deadline
        if final or (result and sentence_complete(result.text,result.language)):
            results.extend(self.flush())
        if final: self.finalized=True
        return results
