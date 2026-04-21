import os
import sys
import time
from typing import Any

from ..workers import WorkerPipe, WorkerCmd

__pipe: WorkerPipe = None
__context: dict[str, Any] = None
def __worker_loop():
    global __pipe, __context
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
                if fArgs is not None: __pipe.write((WorkerCmd.ReadyOk, (tId, __context[func](*fArgs))))
                else: __pipe.write((WorkerCmd.ReadyOk, (tId, __context[func]())))
            except BaseException as ex:
                __pipe.write((WorkerCmd.ReadyError, (tId, ex)))
            endTime = time.time() + 10
        else:
            if shutdown: break # all taks finished, end of line
            if time.time() > endTime:
                raise TimeoutError('Worker was dormant for too long, MainProcess assumed dead')
            time.sleep(0.01)
    __pipe.write((WorkerCmd.Exit, 'Shutdown'))

def main(context: dict[str, Any]):
    global __pipe, __context
    __context = context
    inFile, outFile = sys.argv[1], sys.argv[2]
    __pipe = WorkerPipe(inFile, outFile)
    try:
        func, args = __pipe.read(10)
        if args is not None: __pipe.write(context[func](*args))
        else: __pipe.write(context[func]())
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