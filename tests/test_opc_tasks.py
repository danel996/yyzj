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
