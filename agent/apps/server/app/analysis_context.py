"""Bounded references and text cache; no model, filesystem access or user writes."""
from collections import OrderedDict
import threading
import time


def clipped(text, limit):
    if len(text)<=limit:return text
    mark='\n[…中段省略；保留开头与最新结尾…]\n'
    head=max(0,(limit-len(mark))//3)
    tail=max(0,limit-len(mark)-head)
    return text[:head]+mark+(text[-tail:] if tail else '')


def recent_history(history, count=12, limit=16000):
    kept=[];remaining=limit
    for item in reversed((history or [])[-count:]):
        if remaining<100:break
        text=str(item.get('content') or '')
        if not text:continue
        prefix='用户：' if item.get('role')=='user' else '助手：'
        line=prefix+clipped(text,remaining-len(prefix))
        kept.append(line);remaining-=len(line)+1
    return '\n'.join(reversed(kept))


class TextCache:
    """Bounded, process-local cache; caller must reauthorize and hash before get."""
    def __init__(self, max_chars=8_000_000, ttl=300):
        self.data=OrderedDict();self.lock=threading.RLock();self.size=0
        self.max_chars=max_chars;self.ttl=ttl

    def get(self,key):
        with self.lock:
            entry=self.data.get(key)
            if entry is None:return None
            expires,text=entry
            if expires<time.monotonic():
                self.size-=len(text);del self.data[key];return None
            self.data.move_to_end(key)
            return text

    def put(self,key,text):
        if len(text)>self.max_chars:return
        with self.lock:
            old=self.data.pop(key,None)
            if old:self.size-=len(old[1])
            self.data[key]=(time.monotonic()+self.ttl,text);self.size+=len(text)
            while self.size>self.max_chars or len(self.data)>64:
                _,(_,removed)=self.data.popitem(last=False);self.size-=len(removed)


FILE_TEXT_CACHE=TextCache()
