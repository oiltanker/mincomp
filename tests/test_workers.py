import pytest
import time

from mincomp.core.workers import WorkerExecutor


def test_basic_execution():
    ex = WorkerExecutor(workers=1)
    f = ex.submit("__loopBack", 1, 2)
    assert f.result(timeout=5) == (1, 2)
    ex.shutdown()


def test_multiple_tasks():
    ex = WorkerExecutor(workers=2)
    futures = [ex.submit("__loopBack", i) for i in range(5)]
    results = [f.result(timeout=5) for f in futures]
    assert sorted(results) == [(i,) for i in range(5)]
    ex.shutdown()


def test_exception_propagation():
    ex = WorkerExecutor(workers=1)
    f = ex.submit("__fail")
    with pytest.raises(Exception):
        f.result(timeout=5)
    ex.shutdown()


def test_cancellation():
    ex = WorkerExecutor(workers=1)

    f = ex.submit("__loopBack", 42)
    cancelled = f.cancel()

    if cancelled:
        assert f.cancelled()
    else:
        # already running → should still complete
        assert f.result(timeout=5) == (42,)

    ex.shutdown()


def test_many_tasks():
    ex = WorkerExecutor(workers=2)
    futures = [ex.submit("__loopBack", i) for i in range(20)]
    results = [f.result(timeout=10) for f in futures]
    assert len(results) == 20
    ex.shutdown()


def test_shutdown_blocks_submit():
    ex = WorkerExecutor(workers=1)
    ex.shutdown()

    with pytest.raises(RuntimeError):
        ex.submit("__loopBack", 1)