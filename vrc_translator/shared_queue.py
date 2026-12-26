"""One inference slot, bounded priority queue, independent from Qt/HTTP threads."""
from concurrent.futures import Future
from dataclasses import dataclass,field
from contextlib import contextmanager
import heapq
import itertools
import queue
import threading
import time
import uuid


class ServiceError(RuntimeError):
    def __init__(self,message,status=503,code='engine_unavailable'):
        super().__init__(message); self.status=status; self.code=code


class PriorityGate:
    """Limit external inference waiters, yielding between document segments."""
    def __init__(self,limit):
        self.limit=limit; self.active=0; self.waiters=[]; self.sequence=itertools.count(); self.condition=threading.Condition()
    @contextmanager
    def slot(self,priority,check):
        ticket=(priority,next(self.sequence)); acquired=False
        with self.condition:
            self.waiters.append(ticket)
            try:
                while True:
                    check()
                    first=min(self.waiters,key=lambda t:(t[0](),t[1]))
                    if self.active<self.limit and first is ticket:
                        self.waiters.remove(ticket); self.active+=1; acquired=True; break
                    self.condition.wait(.05)
            finally:
                if ticket in self.waiters: self.waiters.remove(ticket)
        try: yield
        finally:
            if acquired:
                with self.condition: self.active-=1; self.condition.notify_all()


@dataclass(order=True)
class Job:
    priority:int
    sequence:int
    id:str=field(compare=False)
    payload:dict=field(compare=False)
    deadline:float=field(compare=False)
    future:Future=field(compare=False)


class SharedQueue:
    def __init__(self,limit=64):
        self.limit=limit; self.condition=threading.Condition(); self.pending=[]; self.current=None
        self.sequence=itertools.count(); self.jobs=None; self.control=None; self.ready=False
        self.model=None; self.closed=False; self.generation=0
        self.thread=threading.Thread(target=self._run,daemon=True,name='translation-scheduler'); self.thread.start()

    def attach(self,jobs,control):
        self.detach(); self.jobs=jobs; self.control=control

    def set_ready(self,model):
        with self.condition:
            self.model=model; self.ready=True; self.condition.notify_all()

    def detach(self):
        with self.condition:
            self.ready=False; self.model=None; self.jobs=None; self.generation+=1
            for job in self.pending+([self.current] if self.current else []):
                if not job.future.done(): job.future.set_exception(ServiceError('翻訳エンジンが停止または切り替え中です。'))
            self.pending.clear(); self.current=None; self.condition.notify_all()

    def submit(self,payload,priority,deadline):
        with self.condition:
            if not self.ready: raise ServiceError('翻訳エンジンを開始してください。')
            self.pending=[x for x in self.pending if not x.future.done()]; heapq.heapify(self.pending)
            # Reserve a few slots for realtime voice even under a bulk API load.
            limit=self.limit if priority<2 else max(1,self.limit-8)
            if len(self.pending)>=limit: raise ServiceError('翻訳キューが一杯です。',429,'queue_full')
            if priority==0 and sum(j.priority==0 for j in self.pending)>=4:
                raise ServiceError('音声処理が追いつきません。',429,'voice_queue_full')
            future=Future(); job=Job(priority,next(self.sequence),uuid.uuid4().hex,payload,deadline,future)
            heapq.heappush(self.pending,job)
            future.add_done_callback(lambda f:self._cancel(job) if f.cancelled() else None)
            self.condition.notify_all(); return future

    def _cancel(self,job):
        with self.condition:
            if self.current is job and self.control:
                try: self.control.put_nowait(('cancel',job.id))
                except (queue.Full,OSError,ValueError): pass
            self.condition.notify_all()

    def promote(self,future,priority):
        with self.condition:
            for job in self.pending:
                if job.future is future: job.priority=min(job.priority,priority)
            heapq.heapify(self.pending); self.condition.notify_all()

    def complete(self,identity,result=None,error=None):
        with self.condition:
            job=self.current
            if not job or job.id!=identity: return
            if not job.future.done():
                if error: job.future.set_exception(ServiceError(error.get('message','翻訳に失敗しました。'),error.get('status',502),error.get('code','translation_failed')))
                else: job.future.set_result(result)
            self.current=None; self.condition.notify_all()

    def snapshot(self):
        with self.condition:
            return {'ready':self.ready,'model':self.model,'active':int(self.current is not None),
                    'queued':sum(not j.future.done() for j in self.pending)}

    def _run(self):
        while True:
            with self.condition:
                if self.closed: return
                if self.current and time.monotonic()>=self.current.deadline and not self.current.future.done():
                    self.current.future.set_exception(ServiceError('翻訳がタイムアウトしました。',504,'timeout'))
                    self._cancel(self.current)
                if not self.ready or self.current or not self.pending:
                    self.condition.wait(.05); continue
                job=heapq.heappop(self.pending)
                if job.future.done(): continue
                if time.monotonic()>=job.deadline:
                    job.future.set_exception(ServiceError('待機中にタイムアウトしました。',504,'timeout')); continue
                self.current=job
                try: self.jobs.put_nowait({**job.payload,'id':job.id,'deadline':job.deadline})
                except (queue.Full,OSError,ValueError):
                    self.current=None; job.future.set_exception(ServiceError('推論プロセスへ接続できません。'))

    def close(self):
        self.detach()
        with self.condition: self.closed=True; self.condition.notify_all()
        self.thread.join(2)
