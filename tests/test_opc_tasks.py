"""OPC 工作面任务管理：all / active 模式的启动、停止与切换。"""
import asyncio
from types import SimpleNamespace

from yyzj.server.opc_tasks import OpcTasks


class _Registry:
    def __init__(self, face_ids):
        self._faces = {fid: SimpleNamespace(face_id=fid) for fid in face_ids}

    def get(self, face_id):
        return self._faces[face_id]


async def _fake_loop(rt, registry, hub, publish, run):
    rt.starts = getattr(rt, "starts", 0) + 1
    try:
        await asyncio.Event().wait()
    finally:
        rt.stopped = True


def test_opc_tasks_activate_stops_previous_face():
    async def run():
        registry = _Registry(["a", "b"])
        tasks = OpcTasks(registry, None, None, None, loop_fn=_fake_loop)
        await tasks.start_all(["a", "b"])
        await asyncio.sleep(0)
        assert sorted(tasks.active_ids()) == ["a", "b"]

        active = await tasks.activate("b")
        assert active == ["b"]
        assert registry.get("a").stopped is True

        await tasks.stop_all()
        assert tasks.active_ids() == []
        assert registry.get("b").stopped is True

    asyncio.run(run())


def test_restart_only_target_face():
    async def run():
        registry = _Registry(["a", "b"])
        tasks = OpcTasks(registry, None, None, None, loop_fn=_fake_loop)
        await tasks.start_all(["a", "b"])
        await asyncio.sleep(0)
        b_starts = registry.get("b").starts

        result = await tasks.restart("a")
        await asyncio.sleep(0)
        assert result["restarted"] is True
        assert registry.get("a").starts == 2
        assert registry.get("b").starts == b_starts
        assert sorted(tasks.active_ids()) == ["a", "b"]
        await tasks.stop_all()

    asyncio.run(run())
