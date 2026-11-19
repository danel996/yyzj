"""OPC UA 现场诊断：连接一次，抽查首/中/尾支架并读取点位属性。

只用于页面“测试连接”和现场排障，不参与实时采集。
"""
from __future__ import annotations

from datetime import datetime

from asyncua import ua

from yyzj.config import SourceCfg

from .client import OpcUaReader, build_targets_for_indices

_DATA_TYPE_NAMES = {
    ua.ObjectIds.Boolean: "Boolean",
    ua.ObjectIds.SByte: "SByte",
    ua.ObjectIds.Byte: "Byte",
    ua.ObjectIds.Int16: "Int16",
    ua.ObjectIds.UInt16: "UInt16",
    ua.ObjectIds.Int32: "Int32",
    ua.ObjectIds.UInt32: "UInt32",
    ua.ObjectIds.Int64: "Int64",
    ua.ObjectIds.UInt64: "UInt64",
    ua.ObjectIds.Float: "Float",
    ua.ObjectIds.Double: "Double",
    ua.ObjectIds.String: "String",
    ua.ObjectIds.DateTime: "DateTime",
    ua.ObjectIds.Guid: "Guid",
    ua.ObjectIds.ByteString: "ByteString",
}

_INVALID_VALUES = {"", "-1", "-1.0", "none", "null", "nan"}

# 压力点位允许 String（mock/演示契约）或数值类型（现场 40108 实际为 Double）。
# 只有布尔、时间、GUID 等非压力类型才提示。
_PRESSURE_DATA_TYPES = {
    "String",
    "SByte", "Byte", "Int16", "UInt16", "Int32", "UInt32",
    "Int64", "UInt64", "Float", "Double",
}


def _data_type_name(node_id) -> str | None:
    if node_id is None:
        return None
    identifier = getattr(node_id, "Identifier", None)
    return _DATA_TYPE_NAMES.get(identifier, str(node_id))


def _timestamp(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        try:
            value = value.astimezone()
        except (ValueError, OSError):
            pass
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def _status_name(status) -> str | None:
    if status is None:
        return None
    return getattr(status, "name", None) or str(status)


async def probe(source: SourceCfg, indices: list[int] | None = None) -> dict:
    """连接一次，抽查指定支架（默认首/中/尾）并返回诊断结果。"""
    if str(source.node_id_mode).lower() != "string":
        raise ValueError("当前主项目 OPC 采集只支持 node_id_mode='string'")

    start = int(source.index_start)
    end = int(source.index_end)
    if indices is None:
        indices = [start, (start + end) // 2, end]
    tested = sorted({int(i) for i in indices if start <= int(i) <= end})
    if not tested:
        raise ValueError("抽查支架范围为空")

    reader = OpcUaReader(source)
    warnings: list[str] = []
    samples: list[dict] = []
    namespaces: list[dict] = []
    try:
        await reader.connect()
        assert reader.client is not None
        client = reader.client
        namespace_array = await client.get_namespace_array()
        namespaces = [{"index": i, "uri": str(uri)} for i, uri in enumerate(namespace_array)]
        if not 0 <= int(source.namespace_index) < len(namespace_array):
            warnings.append(
                f"命名空间 ns={source.namespace_index} 不存在；服务端共有 {len(namespace_array)} 个命名空间")

        targets = build_targets_for_indices(source, tested)
        for target in targets:
            item = {
                "support": target.index,
                "point": target.point,
                "node_id": target.node_id,
                "value": None,
                "data_type": None,
                "status": None,
                "source_timestamp": None,
                "server_timestamp": None,
                "error": None,
            }
            try:
                node = client.get_node(target.node_id)
                data_value = await node.read_data_value()
                data_type = await node.read_data_type()
                item["value"] = data_value.Value.Value if data_value.Value is not None else None
                item["status"] = _status_name(data_value.StatusCode)
                item["source_timestamp"] = _timestamp(data_value.SourceTimestamp)
                item["server_timestamp"] = _timestamp(data_value.ServerTimestamp)
                item["data_type"] = _data_type_name(data_type)
                status = data_value.StatusCode
                if status is not None and status.is_bad():
                    item["error"] = _status_name(status)
            except Exception as exc:
                item["error"] = str(exc)
            samples.append(item)
    finally:
        await reader.close()

    for item in samples:
        if item["error"]:
            warnings.append(
                f"支架 {item['support']} {item['point']} 读取失败：{item['error']}")
            continue
        value = item["value"]
        text = "" if value is None else str(value).strip().lower()
        if text in _INVALID_VALUES:
            warnings.append(f"支架 {item['support']} {item['point']} 没有有效压力值：{value!r}")
        if item["data_type"] and item["data_type"] not in _PRESSURE_DATA_TYPES:
            warnings.append(
                f"支架 {item['support']} {item['point']} 数据类型为 {item['data_type']}，"
                "压力点位只支持 String 或数值类型")

    first_support = tested[0]
    sample = {
        item["point"]: item["value"]
        for item in samples
        if item["support"] == first_support
    }
    # 同一类问题（如 6 个点都是 Double）只提示一次。
    warnings = list(dict.fromkeys(warnings))
    return {
        "ok": True,
        "connected": True,
        "url": source.url,
        "namespace_index": int(source.namespace_index),
        "namespaces": namespaces,
        "tested_support": first_support,
        "tested_supports": tested,
        "rows": len(samples),
        "sample": sample,
        "samples": samples,
        "warnings": warnings,
    }
