"""主项目内置 OPC UA 采集客户端（只保留批量读取）。"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from asyncua import Client, ua
from asyncua.client.ua_client import UaClientState
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID
from asyncua.crypto.cert_gen import generate_self_signed_app_certificate

from yyzj.config import SourceCfg
from yyzj.ingest import demo_pace

log = logging.getLogger("yyzj.opcua")

_SECURITY_POLICIES = {
    "Basic128Rsa15",
    "Basic256",
    "Basic256Sha256",
    "Aes128_Sha256_RsaOaep",
    "Aes256_Sha256_RsaPss",
}

# 连接/传输层异常：必须抛给采集循环重建连接，不能当成单点坏值吞掉，
# 否则顶栏会一直显示“已连接”，实际读取已全部失败。
_CONNECTION_ERRORS = (ConnectionError, OSError, asyncio.TimeoutError)

# 服务端关闭会话/通道时，批量读可能不抛异常，而是把点位状态统一置为 Bad；
# 这些状态同样代表连接不可用。BadNodeIdUnknown 等配置类错误不在其中。
_LOST_STATUS_CODES = {
    "BadConnectionClosed",
    "BadNotConnected",
    "BadServerNotConnected",
    "BadSessionClosed",
    "BadSessionIdInvalid",
    "BadSessionNotActivated",
    "BadSecureChannelClosed",
    "BadSecureChannelIdInvalid",
    "BadShutdown",
    "BadServerHalted",
    "BadCommunicationError",
    "BadTimeout",
}


def is_connection_loss(exc: BaseException) -> bool:
    """判断异常是否代表连接/会话不可用（需要重连），而非单点或配置错误。"""
    if isinstance(exc, _CONNECTION_ERRORS):
        return True
    code = getattr(exc, "code", None)
    if code is None:
        return False
    try:
        return ua.StatusCode(code).name in _LOST_STATUS_CODES
    except (TypeError, ValueError):
        return False


def _client_certificate() -> tuple[Path, Path]:
    """生成/复用客户端自签名证书；安全策略非 None 时 asyncua 需要证书和私钥。"""
    base = Path.cwd() / "var" / "opcua"
    base.mkdir(parents=True, exist_ok=True)
    cert_path = base / "client_cert.pem"
    key_path = base / "client_key.pem"
    if cert_path.is_file() and key_path.is_file():
        return cert_path, key_path
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    cert = generate_self_signed_app_certificate(
        key, "yyzj-opc-client", {"organizationName": "yyzj"}, [],
        [ExtendedKeyUsageOID.CLIENT_AUTH], days=3650,
    )
    key_path.write_bytes(key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    ))
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


def _format_timestamp(value) -> str | None:
    """OPC SourceTimestamp → 本机本地时间字符串；失败时退回原值。"""
    if value is None:
        return None
    try:
        return value.astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except (AttributeError, ValueError, OSError):
        return str(value)


@dataclass
class Target:
    index: int
    point: str
    node_id: str
    value: object = None
    error: str = ""
    source_timestamp: object = None


def node_id_for(source: SourceCfg, index: int, point: str) -> str:
    """按现场字符串模板生成一个点位的 NodeId。"""
    point_id = str((source.point_ids or {}).get(point, point))
    return str(source.node_id_template).format(
        namespace=int(source.namespace_index), index=index, index_num=index,
        point=point, point_id=point_id)


def build_targets(source: SourceCfg) -> list[Target]:
    """按支架范围/点位模板构造 OPC UA 目标。"""
    if str(source.node_id_mode).lower() != "string":
        raise ValueError("当前主项目 OPC 采集只支持 node_id_mode='string'")
    targets: list[Target] = []
    points = [str(p) for p in source.points]
    for index in range(int(source.index_start), int(source.index_end) + 1, int(source.index_step)):
        for point in points:
            targets.append(Target(index=index, point=point,
                                  node_id=node_id_for(source, index, point)))
    return targets


def build_targets_for_indices(source: SourceCfg, indices: list[int]) -> list[Target]:
    """只构造指定支架的目标，供首/中/尾抽查使用。"""
    if str(source.node_id_mode).lower() != "string":
        raise ValueError("当前主项目 OPC 采集只支持 node_id_mode='string'")
    targets: list[Target] = []
    points = [str(p) for p in source.points]
    for index in indices:
        for point in points:
            targets.append(Target(index=int(index), point=point,
                                  node_id=node_id_for(source, int(index), point)))
    return targets


class OpcUaReader:
    """一次连接、多轮批量读取；断线由外层循环负责重连。"""

    def __init__(self, source: SourceCfg,
                 on_connection_lost: Callable[[Exception], Awaitable[None]] | None = None,
                 time_provider: Callable[[], tuple[datetime, str]] | None = None):
        self.source = source
        self.client: Client | None = None
        self.targets = build_targets(source)
        self.cycle = 0
        self._batch = 200
        self._clock: datetime | None = None
        self.last_time_source = "local"
        # mock 演示面：业务时钟起点/步进由采集循环按 demo_pace 推算后注入；
        # 同时每轮读 mock 的只读节点 demo/cut_index（原表刀号），供核对进度。
        self._demo_start: datetime | None = None
        self._demo_step = 0.0
        self._demo_node: str | None = None
        self.last_demo_cut_index: int | None = None
        self.last_demo_state: str | None = None
        self._time_provider = time_provider
        # asyncua 的 supervisor 每秒探活；断开后用它立即更新大屏状态，
        # 不必等到下一轮采集才发现。
        self._on_connection_lost = on_connection_lost

    def configure_demo(self, start: datetime | None, step_seconds: float,
                       cut_index_node: str | None) -> None:
        """开启演示节奏：业务时钟从 start 起、每读一次前进 step_seconds 秒。"""
        self._demo_start = start
        self._demo_step = max(0.0, float(step_seconds))
        self._demo_node = cut_index_node
        self._clock = None

    async def _read_demo_cut_index(self) -> int | None:
        """读 mock 的 demo/cut_index；节点不存在/值非法返回 None（不当断线处理）。"""
        if not self._demo_node or self.client is None:
            return None
        try:
            value = await self.client.get_node(self._demo_node).read_value()
            return int(value) if value is not None and int(value) > 0 else None
        except Exception as exc:
            if is_connection_loss(exc):
                raise ConnectionError(f"OPC UA 连接已断开：{exc}") from exc
            return None

    async def _read_demo_state(self) -> str | None:
        """读 mock 的 demo/state（waiting/running/finished/out_of_range）；读不到返回 None。"""
        if not self._demo_node or self.client is None:
            return None
        node_id = self._demo_node.rsplit(";s=", 1)[0] + ";s=" + demo_pace.STATE_NODE
        try:
            value = await self.client.get_node(node_id).read_value()
            return str(value) if value else None
        except Exception as exc:
            if is_connection_loss(exc):
                raise ConnectionError(f"OPC UA 连接已断开：{exc}") from exc
            return None

    def _next_stamp(self, frozen: bool = False) -> str | None:
        """模拟时钟（演示节奏或旧的 time_step_seconds）；真实时钟返回 None。

        frozen=True（mock 还在等开始指令）时演示时钟不前进、也不记录：等待多久，
        开始后第一刀与历史末刀的间隔都仍是正常的刀间隔，不会被等待时间拉长。
        """
        if self._demo_step > 0:
            if frozen:
                self._clock = None
                return (self._demo_start or datetime.now().replace(microsecond=0)
                        ).strftime("%Y-%m-%d %H:%M:%S")
            if self._clock is None:
                self._clock = self._demo_start or datetime.now().replace(microsecond=0)
            else:
                self._clock += timedelta(seconds=self._demo_step)
            return self._clock.strftime("%Y-%m-%d %H:%M:%S")
        step = float(getattr(self.source, "time_step_seconds", 0.0) or 0.0)
        if step <= 0:
            return None
        if self._clock is None:
            # mock 时钟从下一个 5 分钟整点开始，确保每轮都落在判断周期上
            base = datetime.now().replace(second=0, microsecond=0)
            rem = base.minute % 5
            if rem:
                base += timedelta(minutes=5 - rem)
            self._clock = base
        else:
            self._clock += timedelta(seconds=step)
        return self._clock.strftime("%Y-%m-%d %H:%M:%S")

    def _now_provider(self) -> tuple[datetime, str]:
        """采集时间来源：优先 OPC 服务器时钟，不可用时回退本机时间。"""
        if callable(self._time_provider):
            try:
                return self._time_provider()
            except Exception:
                log.warning("读取 OPC 时钟失败，回退本机时间", exc_info=True)
        return datetime.now(), "local"

    async def connect(self):
        self.client = Client(url=self.source.url, timeout=float(self.source.timeout_seconds))
        self.client.connection_lost_callback = self._on_connection_lost
        username = str(getattr(self.source, "username", "") or "").strip()
        if username:
            self.client.set_user(username)
            self.client.set_password(str(getattr(self.source, "password", "") or ""))
        security_policy = str(getattr(self.source, "security_policy", "None") or "None")
        if security_policy not in ("None", ""):
            if security_policy not in _SECURITY_POLICIES:
                raise ValueError(f"不支持的 OPC 安全策略：{security_policy}")
            cert_path, key_path = _client_certificate()
            self.client.set_security_string(
                f"{security_policy},SignAndEncrypt,{cert_path},{key_path}")
        await self.client.connect()
        log.info("OPC UA 已连接：%s，点位 %d 个", self.source.url, len(self.targets))

    async def close(self):
        if self.client is not None:
            try:
                await self.client.disconnect()
            except Exception:
                pass
            self.client = None

    async def read_server_time(self):
        """读取标准节点 ServerStatus.CurrentTime（i=2258，UTC）。"""
        self._ensure_connected()
        node = self.client.get_node("i=2258")
        return await node.read_value()

    def _ensure_connected(self) -> None:
        """连接不可用时立即抛错，让采集循环进入重连而不是继续“假在线”。"""
        if self.client is None:
            raise RuntimeError("OPC UA 未连接")
        state = self.client.state
        if state is not UaClientState.CONNECTED:
            raise ConnectionError(f"OPC UA 连接已断开（{getattr(state, 'value', state)}），等待重连")

    async def read_rows(self) -> list[dict]:
        """读取一轮，返回 Excel 识别内核要求的行（每支架一行）。"""
        self._ensure_connected()
        before = await self._read_demo_cut_index()
        for target in self.targets:
            target.value = None
            target.error = ""
            target.source_timestamp = None
        for offset in range(0, len(self.targets), self._batch):
            chunk = self.targets[offset:offset + self._batch]
            nodes = [self.client.get_node(t.node_id) for t in chunk]
            try:
                values = await self.client.read_attributes(nodes)
            except Exception as exc:
                # 断线/超时是整条连接的问题：抛给外层关闭连接并重连。
                if is_connection_loss(exc) or self.client.state is not UaClientState.CONNECTED:
                    raise ConnectionError(f"OPC UA 连接已断开：{exc}") from exc
                for target in chunk:
                    target.error = f"读取失败：{exc}"
                continue
            for target, data_value in zip(chunk, values):
                status = data_value.StatusCode
                if status is not None and status.is_bad():
                    target.error = status.name
                    continue
                target.value = data_value.Value.Value if data_value.Value is not None else None
                target.source_timestamp = getattr(data_value, "SourceTimestamp", None)

        # 服务端可能在两次批量读之间断开：状态变化要立即上报。
        self._ensure_connected()
        # 全部点位都返回“连接已关闭”类状态时，同样按断线处理。
        if self.targets:
            errors = [t.error for t in self.targets]
            lost = [error for error in errors if error in _LOST_STATUS_CODES]
            if lost and all(errors):
                raise ConnectionError(f"OPC UA 连接已断开（{lost[0]}），等待重连")

        # 压力读取前后各读一次刀号：两次不同说明 mock 恰好在这轮中间换了刀，
        # 本轮刀号视为未知（不做核对），避免误判。
        after = await self._read_demo_cut_index()
        self.last_demo_cut_index = after if after == before else None
        self.last_demo_state = await self._read_demo_state()
        stamp = self._next_stamp(frozen=bool(self._demo_node) and self.last_demo_state == "waiting")
        if stamp is not None:
            self.last_time_source = "mock"
        else:
            # 采集时间以 OPC 服务器时钟为准（现场机与服务器时钟不保证一致，
            # 见设计定稿 Q20/Q26）；服务器时间不可用时回退本机时间并标记来源。
            now_local, source = self._now_provider()
            stamp = now_local.strftime("%Y-%m-%d %H:%M:%S")
            self.last_time_source = source
        self.cycle += 1
        points = [str(p) for p in self.source.points]
        by_index: dict[int, dict[str, Target]] = {}
        for target in self.targets:
            by_index.setdefault(target.index, {})[target.point] = target
        rows = []
        for index in sorted(by_index):
            values = []
            errors = []
            stamps = []
            for point in points:
                target = by_index[index].get(point)
                if target is None or target.error:
                    values.append(None)
                    if target is not None and target.error:
                        errors.append(f"{point}:{target.error}")
                else:
                    values.append(target.value)
                if target is not None and target.source_timestamp is not None:
                    text = _format_timestamp(target.source_timestamp)
                    if text:
                        stamps.append(text)
            rows.append({"采集时间": stamp, "轮次": self.cycle, "支架编号": index,
                         "左前立柱压力": values[0] if len(values) > 0 else None,
                         "右前立柱压力": values[1] if len(values) > 1 else None,
                         "源时间": max(stamps) if stamps else None,
                         "异常": "; ".join(errors)})
        return rows


async def send_demo_start(source: SourceCfg, start_cut: int, hold_seconds: float) -> str | None:
    """给 mock 发开始指令：写 demo/start_cut 与 demo/hold_seconds，返回写入后的 demo/state。

    用独立的短连接，不占用采集循环的连接；连不上或节点不存在时抛 ConnectionError，
    由调用方转成给操作员看的提示。
    """
    reader = OpcUaReader(source)
    ns = int(source.namespace_index)
    try:
        await reader.connect()
        client = reader.client
        # 先写出刀间隔再写起始刀：mock 看到起始刀就会立即读间隔
        await client.get_node(demo_pace.node_id(demo_pace.HOLD_SECONDS_NODE, ns)).write_value(
            ua.DataValue(ua.Variant(float(hold_seconds), ua.VariantType.Double)))
        await client.get_node(demo_pace.node_id(demo_pace.START_CUT_NODE, ns)).write_value(
            ua.DataValue(ua.Variant(int(start_cut), ua.VariantType.Int32)))
        await asyncio.sleep(0.5)  # mock 约 0.2 秒轮询一次开始指令
        value = await client.get_node(demo_pace.node_id(demo_pace.STATE_NODE, ns)).read_value()
        return str(value) if value else None
    except Exception as exc:
        raise ConnectionError(f"{type(exc).__name__}: {exc}") from exc
    finally:
        await reader.close()


async def send_demo_reset(source: SourceCfg) -> dict:
    """给 mock 发重新演示指令：demo/reset 递增一次，返回复位后的状态与刀号。

    mock 收到后清空回放位置、压力写 -1、状态回 waiting；服务端随后再发开始指令。
    与开始指令一样使用独立短连接，连不上或节点不存在时抛 ConnectionError。
    """
    reader = OpcUaReader(source)
    ns = int(source.namespace_index)
    try:
        await reader.connect()
        client = reader.client
        node = client.get_node(demo_pace.node_id(demo_pace.RESET_NODE, ns))
        current = int(await node.read_value() or 0)
        await node.write_value(ua.DataValue(
            ua.Variant(current + 1, ua.VariantType.Int32)))
        await asyncio.sleep(0.5)  # mock 约 0.2 秒轮询一次复位指令
        state = await client.get_node(
            demo_pace.node_id(demo_pace.STATE_NODE, ns)).read_value()
        cut = await client.get_node(
            demo_pace.node_id(demo_pace.CUT_INDEX_NODE, ns)).read_value()
        return {"state": str(state) if state else None,
                "cut_index": int(cut) if cut is not None else None}
    except Exception as exc:
        raise ConnectionError(f"{type(exc).__name__}: {exc}") from exc
    finally:
        await reader.close()
