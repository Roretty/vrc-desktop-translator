"""Read only GGUF metadata, without mapping or loading the tensor weights."""
import struct

def read_metadata(path):
    with open(path,'rb') as file:
        def number(fmt):
            size=struct.calcsize(fmt); raw=file.read(size)
            if len(raw)!=size: raise ValueError('GGUFヘッダーが不完全です。')
            return struct.unpack('<'+fmt,raw)[0]
        def string(keep=True):
            length=number('Q')
            if length>64*1024*1024: raise ValueError('GGUF文字列が大きすぎます。')
            if not keep: file.seek(length,1); return None
            return file.read(length).decode('utf-8')
        formats={0:'B',1:'b',2:'H',3:'h',4:'I',5:'i',6:'f',7:'?',10:'Q',11:'q',12:'d'}
        def value(kind,keep=True):
            if kind==8: return string(keep)
            if kind==9:
                item_kind,count=number('I'),number('Q')
                if count>10_000_000: raise ValueError('GGUF配列が大きすぎます。')
                if item_kind in formats: file.seek(struct.calcsize(formats[item_kind])*count,1)
                else:
                    for _ in range(count): value(item_kind,False)
                return None
            return number(formats[kind])
        if file.read(4)!=b'GGUF' or number('I') not in (2,3): raise ValueError('GGUF形式ではありません。')
        number('Q'); count=number('Q')
        if count>100000: raise ValueError('GGUFメタデータが大きすぎます。')
        metadata={}
        for _ in range(count):
            key=string(); kind=number('I'); item=value(kind,kind!=9)
            if item is not None: metadata[key]=item
        return metadata
