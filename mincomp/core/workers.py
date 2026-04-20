from io import BufferedReader, BufferedWriter
import subprocess
import sys, os
from typing import Any
import pickle
import time
from concurrent.futures import Executor, Future
import threading
from queue import Empty, Queue
from tempfile import NamedTemporaryFile

class WorkerPipe:
    def __init__(self, fileIn: str, fileOut: str):
        self.__fileIn = fileIn
        self.__fileOut = fileOut
        self.__bytesIn = open(self.__fileIn, 'rb+')
        self.__bytesOut = open(self.__fileOut, 'wb+')
        self.__inSize = 0
    
    def close(self):
        if not self.__bytesIn.closed: self.__bytesIn.close()
        if not self.__bytesOut.closed: self.__bytesOut.close()

    def read(self, timeout: float | None = None) -> Any:
        def getBytes(size: int, timeout: float | None = None) -> bytes:
            endTime = time.time() + timeout if timeout is not None else None
            while True:
                if self.__inSize - self.__bytesIn.tell() < size:
                    self.__inSize = os.path.getsize(self.__fileIn)

                if self.__inSize - self.__bytesIn.tell() >= size:
                    chunks, remaining = [], size
                    while remaining > 0:
                        chunk = self.__bytesIn.read(remaining)
                        chunks.append(chunk)
                        remaining -= len(chunk)
                    return b''.join(chunks)
                
                if endTime is not None and time.time() > endTime:
                    raise TimeoutError('Could not read WorkerPipe, timeout reached.')
                else: time.sleep(0.01)

        msgLen = int.from_bytes(getBytes(4, timeout), 'big')
        return pickle.loads(getBytes(msgLen, timeout))

    def write(self, obj: Any) -> None:
        data = pickle.dumps(obj)
        self.__bytesOut.write(len(data).to_bytes(4, 'big'))
        self.__bytesOut.write(data)
        self.__bytesOut.flush()

class WorkerCmd:
    Noop = 0,
    Alive = 1
    ReadyOk = 2
    ReadyError = 3
    Task = 4
    Cancel = 5
    Halt = 6
    Shutdown = 7
    Exit = 8

__pipe: WorkerPipe = None
def __worker_main():
    global __pipe
    __pipe.write((WorkerCmd.Alive, None))

    tasks: list[tuple[int, Any]] = []
    endTime = time.time() + 10
    halt, shutdown = False, False
    while not halt:
        if not shutdown:
            commHappened = False
            while True:
                try: cmd, args = __pipe.read(0)
                except TimeoutError: break
                commHappened = True

                if cmd == WorkerCmd.Noop:
                    pass
                elif cmd == WorkerCmd.Halt:
                    __pipe.write((WorkerCmd.Exit, 'Halt'))
                    halt, shutdown = True, True
                    break
                elif cmd == WorkerCmd.Shutdown:
                    shutdown = True
                elif cmd == WorkerCmd.Task:
                    tId, tArgs = args
                    for eTId, _ in tasks:
                        if tId == eTId: raise RuntimeError(f'Task with id {repr(tId)} is already registered for this worker')
                    tasks.append((tId, tArgs))
                elif cmd == WorkerCmd.Cancel:
                    tId = args
                    found = None
                    for tIdx, task in enumerate(tasks):
                        if tId == task[0]:
                            found = tIdx
                            break
                    if found: tasks.pop(found)
                else:
                    __pipe.write((WorkerCmd.Exit, f'Unsupported command {repr(cmd)}'))
                    raise RuntimeError(f'Unsupported worker command {repr(cmd)}')
            if commHappened: endTime = time.time() + 10
        if halt: break
    
        if len(tasks) > 0:
            tId, tArgs = tasks.pop(0)
            try:
                func, fArgs = tArgs
                if fArgs is not None: __pipe.write((WorkerCmd.ReadyOk, (tId, globals()[func](*fArgs))))
                else: __pipe.write((WorkerCmd.ReadyOk, (tId, globals()[func]())))
            except BaseException as ex:
                __pipe.write((WorkerCmd.ReadyError, (tId, ex)))
            endTime = time.time() + 10
        else:
            if shutdown: break # all taks finished, end of line
            if time.time() > endTime:
                raise TimeoutError('Worker was dormant for too long, MainProcess assumed dead')
            time.sleep(0.01)
    __pipe.write((WorkerCmd.Exit, 'Shutdown'))

__worker__file__ = os.path.abspath(__file__)
__worker_path__ = os.path.dirname(__worker__file__)
__main_pkg_path__ = os.path.split(__worker_path__)[0]
class WorkerError(Exception): pass
class WorkerExecutor(Executor):
    def __init__(self, workers: int = 2):
        self._workers = workers
        self._workerProcs: list[subprocess.Popen] = []
        self._workerQueues: list[Queue[tuple[tuple[str, Any], Future]]] = []
        self._workerPipes: list[WorkerPipe] = []
        self._workerLoads = [0] * self._workers
        self._files: list[str] = []
        self._shutdown, self._halt = False, False
        self._lock = threading.Lock()
        for wIdx in range(workers):
            self._workerQueues.append(Queue())
            with NamedTemporaryFile('r', delete=False) as f: our = f.name
            with NamedTemporaryFile('r', delete=False) as f: theirs = f.name
            self._files.extend((our, theirs))
            pipe = WorkerPipe(our, theirs)
            proc = subprocess.Popen(
                [sys.executable, '-m', 'mincomp.core.workers', theirs, our],
                stdout=sys.stdout, stderr=sys.stderr, stdin=subprocess.DEVNULL, cwd=__worker_path__
            )
            self._workerPipes.append(pipe)
            self._workerProcs.append(proc)
            pipe.write(('__worker_main', tuple()))

        self._thread = threading.Thread(target=self._readerLoop, daemon=True)
        self._thread.start()
    
    def _readerLoop(self):
        nTaskId = [0] * self._workers
        futures: list[list[tuple[int, Future]]] = []
        for _ in range(self._workers): futures.append([])

        def readComs(wIdx: int):
            while True:
                cmd, args = self._workerPipes[wIdx].read(0)

                if cmd == WorkerCmd.Alive:
                    pass
                elif cmd == WorkerCmd.ReadyOk or cmd == WorkerCmd.ReadyError:
                    tId, tRes = args
                    found, future = None, None
                    for tfIdx, tf in enumerate(futures[wIdx]):
                        eTId, eFuture = tf
                        if tId == eTId:
                            found = tfIdx
                            future = eFuture
                            break
                    if found is None: raise WorkerError(f"Unexpected worker task completion: {tId}")
                    if not future.set_running_or_notify_cancel(): continue
                    futures[wIdx].pop(found)
                    with self._lock: self._workerLoads[wIdx] -= 1
                    if cmd == WorkerCmd.ReadyError:
                        future.set_exception(tRes)
                        raise WorkerError(f'Task finished with an error: {tRes}')
                    else:
                        future.set_result(tRes)
                elif cmd == WorkerCmd.Exit:
                    if args not in ('Halt', 'Shutdown'):
                        raise WorkerError(f'Worker has exited, reason: {args}')
                    else: break
                else:
                    raise WorkerError(f"Unexpected worker response: {cmd}")
        
        def cehckCanceledFeatures(wIdx: int):
            canceledIdxs = []
            for tfIdx, tf in enumerate(futures[wIdx]):
                tId, future = tf
                if future.cancelled():
                    canceledIdxs.append(tfIdx)
                    self._workerPipes[wIdx].write((WorkerCmd.Cancel, tId))
            if len(canceledIdxs) > 0:
                for ci in reversed(canceledIdxs): futures[wIdx].pop(ci)
                with self._lock: self._workerLoads[wIdx] -= len(canceledIdxs)

        def halt():
            self._shutdown, self._halt = True, True
            for wIdx in range(self._workers):
                while not self._workerQueues[wIdx].empty(): # no new tasks
                    _, future = self._workerQueues[wIdx].get_nowait()
                    if not future.done(): future.cancel()
                try: # calceling all features and halting
                    cehckCanceledFeatures(wIdx)
                    self._workerPipes[wIdx].write((WorkerCmd.Halt, None))
                except: pass
            for wIdx in range(self._workers):
                try: # did we finish some features before halting?
                    if self._workerProcs[wIdx].poll() is None: self._workerProcs[wIdx].wait()
                    readComs(wIdx)
                except: pass
                for tId, future in futures[wIdx]: # cancel left-over futures
                    if not future.done(): future.cancel()
                self._workerPipes[wIdx].close()
            for f in self._files:
                try: os.remove(f)
                except: pass

        try:
            while not self._shutdown:
                idleCounter = 0
                for wIdx in range(self._workers):
                    while True:
                        try:
                            call, future = self._workerQueues[wIdx].get_nowait()
                            self._workerPipes[wIdx].write((WorkerCmd.Task, (nTaskId[wIdx], call)))
                            futures[wIdx].append((nTaskId[wIdx], future))
                            nTaskId[wIdx] += 1
                        except Empty: break
                    
                    cehckCanceledFeatures(wIdx)
                    try: readComs(wIdx)
                    except TimeoutError: idleCounter +=1

                    rCode = self._workerProcs[wIdx].poll()
                    if rCode != None:
                        raise WorkerError(f'Worker has stopped unexpectadly, return code: {rCode}')
                if idleCounter >= self._workers: time.sleep(0.01) # all idle, suspend
            if self._halt: halt()
            else: # normal shutdown
                for wIdx in range(self._workers):
                    self._workerPipes[wIdx].write((WorkerCmd.Shutdown, None))
                for wIdx in range(self._workers):
                    if self._workerProcs[wIdx].poll() is None: self._workerProcs[wIdx].wait()
                    try: readComs(wIdx)
                    except TimeoutError: pass
                    # cancel left-over futures
                    for tId, future in futures[wIdx]:
                        if not future.done(): future.cancel()
                    self._workerPipes[wIdx].close()
                for f in self._files:
                    try: os.remove(f)
                    except: pass

        except BaseException as e:
            halt()
            raise e

    def submit(self, fn, /, *args, **kwargs) -> Future:
        if self._shutdown:
            raise RuntimeError("Executor has been shut down")

        future = Future()
        call = (fn, args)

        with self._lock:
            wIdx, minLoad = 0, self._workerLoads[0]
            for i in range(1, self._workers):
                if minLoad > self._workerLoads[i]:
                    minLoad = self._workerLoads[i]
                    wIdx = i
            self._workerLoads[wIdx] += 1
            self._workerQueues[wIdx].put((call, future))

        return future

    def shutdown(self, wait=True, *, cancel_futures=False) -> None:
        with self._lock:
            self._shutdown = True
            if cancel_futures:
                self._halt = True
        if wait:
            self._thread.join()


if __name__ == '__main__':
    from ._worker_functions import *
    inFile, outFile = sys.argv[1], sys.argv[2]
    __pipe = WorkerPipe(inFile, outFile)
    try:
        func, args = __pipe.read(10)
        if args is not None: __pipe.write(locals()[func](*args))
        else: __pipe.write(locals()[func]())
    except BaseException as ex:
        __pipe.close()
        for f in (inFile, outFile):
            try: os.remove(f)
            except: pass
        raise ex
    __pipe.close()
    for f in (inFile, outFile):
        try: os.remove(inFile)
        except: pass