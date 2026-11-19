"""OPC 测试连接的数据类型判定：现场 40108 的 Double 与 mock 的 String 都可用。"""
from __future__ import annotations

import asyncio

import pytest
from asyncua import ua

from yyzj.config import SourceCfg
from yyzj.ingest.opcua import probe as probe_mod


class _Node:
    def __init__(self, value, type_id, variant_type):
        self.value = value
        self.type_id = type_id
        self.variant_type = variant_type

    async def read_data_value(self):
        return ua.DataValue(ua.Variant(self.value, self.variant_type))

    async def read_data_type(self):
        return ua.NodeId(self.type_id, 0)


class _Client:
    async def get_namespace_array(self):
        return ["urn:a", "urn:b", "urn:c"]

    def get_node(self, node_id):
        return self.node


class _Reader:
    def __init__(self, source, node=None):
        self.client = _Client()
        self.client.node = node

    async def connect(self):
        return None

    async def close(self):
        return None


def _source() -> SourceCfg:
    return SourceCfg(
        url="opc.tcp://127.0.0.1:1",
        namespace_index=2,
        index_start=1,
        index_end=3,
        points=["左前立柱压力", "右前立柱压力"],
        point_ids={"左前立柱压力": "left_pressure1",
                   "右前立柱压力": "right_pressure1"},
    )


def _probe(monkeypatch, node):
    monkeypatch.setattr(
        probe_mod, "OpcUaReader",
        lambda source: _Reader(source, node))
    return asyncio.run(probe_mod.probe(_source()))


@pytest.mark.parametrize("name,type_id,variant,value", [
    ("String", ua.ObjectIds.String, ua.VariantType.String, "30.20"),
    ("Double", ua.ObjectIds.Double, ua.VariantType.Double, 30.2),
    ("Float", ua.ObjectIds.Float, ua.VariantType.Float, 30.2),
    ("Int32", ua.ObjectIds.Int32, ua.VariantType.Int32, 30),
])
def test_probe_accepts_string_and_numeric_pressure_types(
        monkeypatch, name, type_id, variant, value):
    result = _probe(monkeypatch, _Node(value, type_id, variant))
    assert result["ok"] is True
    assert {item["data_type"] for item in result["samples"]} == {name}
    assert not any("数据类型" in warning for warning in result["warnings"])


def test_probe_warns_on_non_pressure_data_type(monkeypatch):
    result = _probe(monkeypatch, _Node(True, ua.ObjectIds.Boolean,
                                       ua.VariantType.Boolean))
    assert any("只支持 String 或数值类型" in warning
               for warning in result["warnings"])
