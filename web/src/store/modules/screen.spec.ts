// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';

/** 可控的接口响应：按请求顺序排队，测试里决定何时 resolve */
const deferreds = vi.hoisted(() => ({
  surfaces: [] as Array<(value: unknown) => void>,
  surfaceCalls: [] as Array<[number, string | undefined]>,
  opc: [] as Array<(value: unknown) => void>
}));

vi.mock('@/api', () => ({
  setActiveFace: vi.fn(),
  activateFace: vi.fn(async () => ({})),
  fetchFaceList: vi.fn(async () => []),
  fetchOpcStatus: vi.fn(() => new Promise((resolve) => { deferreds.opc.push(resolve); })),
  fetchSurface: vi.fn((limit: number, algorithm?: string) => {
    deferreds.surfaceCalls.push([limit, algorithm]);
    return new Promise((resolve) => { deferreds.surfaces.push(resolve); });
  }),
  putSettings: vi.fn(async () => ({}))
}));

/** jsdom 没有 WebSocket：连接相关路径用假实现占住（readyState 停在 CONNECTING） */
class FakeWebSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  readyState = 0;
  constructor(_url: string) {
    void _url;
  }
  close() {
    this.readyState = 3;
    this.onclose?.();
  }
  onclose: (() => void) | null = null;
}

import { useScreenStore } from './screen';

describe('大屏 store：切面状态治理（T10/T11）', () => {
  beforeEach(() => {
    vi.stubGlobal('WebSocket', FakeWebSocket as unknown as typeof WebSocket);
    setActivePinia(createPinia());
    deferreds.surfaces.length = 0;
    deferreds.surfaceCalls.length = 0;
    deferreds.opc.length = 0;
  });

  it('resetFaceState 清空上一个面的全部状态', () => {
    const store = useScreenStore();
    store.faceId = 'face-a';
    store.reading = { cut_no: 1, distance_m: 1, values: [30] } as never;
    store.liveReading = { values: [30], cut_no: 1 } as never;
    store.prediction = { base_cut: 1, target_cut: 2, values: [] } as never;
    store.alerts = [{ time: '10:00', level: 1, msg: 'x' }] as never;
    store.liveMae = { mae: 1, baseline_mae: 1, n: 1 } as never;
    store.model = { version: 'v1' } as never;
    store.algorithms = { RF_LSTM: { title: 'RF_LSTM' } } as never;
    store.surface = { n_supports: 1, items: [] } as never;
    store.pendingCount = 3;
    store.pendingBacklog = true;
    store.opcStatus = { face_id: 'face-a' } as never;
    store.opcStatusError = '旧错误';

    store.resetFaceState();
    expect(store.reading).toBeNull();
    expect(store.liveReading).toBeNull();
    expect(store.prediction).toBeNull();
    expect(store.alerts).toEqual([]);
    expect(store.liveMae).toBeNull();
    expect(store.model).toBeNull();
    expect(store.algorithms).toEqual({});
    expect(store.surface).toBeNull();
    expect(store.pendingCount).toBe(0);
    expect(store.pendingBacklog).toBe(false);
    expect(store.opcStatus).toBeNull();
    expect(store.opcStatusError).toBe('');
  });

  it('setFace 清空状态并触发抽屉刷新信号，不显示上一个面的曲线', async () => {
    const store = useScreenStore();
    store.faceId = 'face-a';
    store.reading = { cut_no: 405, distance_m: 350, values: [30] } as never;
    store.prediction = { base_cut: 405, target_cut: 406, values: [] } as never;
    store.alerts = [{ time: '10:00', level: 1, msg: 'x' }] as never;
    const tickBefore = store.reviewTick;

    store.setFace('face-b');
    await Promise.resolve();

    expect(store.faceId).toBe('face-b');
    expect(store.reading).toBeNull();      // B 面快照到达前不显示 A 面的读数
    expect(store.prediction).toBeNull();
    expect(store.alerts).toEqual([]);
    expect(store.reviewTick).toBeGreaterThan(tickBefore);   // 审核抽屉据此重新拉列表
  });

  it('loadSurface：切面后的旧响应被丢弃，也不写缓存', async () => {
    const store = useScreenStore();
    store.faceId = 'face-a';
    const first = store.loadSurface();       // A 面请求挂起
    expect(deferreds.surfaces).toHaveLength(1);

    store.setFace('face-b');                  // 切面；setFace 自己也会发一次 B 面请求
    expect(deferreds.surfaces).toHaveLength(2);

    deferreds.surfaces[0]({ n_supports: 2, items: [{ cut_no: 1 }] });   // A 面响应到达
    await first;
    await Promise.resolve();
    expect(store.surface).toBeNull();        // 旧响应既不写 surface 也不写缓存

    // B 面再请求：因为 A 面数据没被写进缓存，不会先闪出 A 面的曲面
    const second = store.loadSurface();
    expect(store.surface).toBeNull();
    deferreds.surfaces.at(-1)!({ n_supports: 2, items: [{ cut_no: 2 }] });
    await second;
    await Promise.resolve();
    expect(store.surface).toEqual({ n_supports: 2, items: [{ cut_no: 2 }] });
  });

  it('loadSurface：RF_LSTM 未启用时回退到第一个启用算法', async () => {
    const store = useScreenStore();
    store.faceId = 'face-a';
    store.algorithms = {
      LightGBM: { title: 'LightGBM' },
      PINN: { title: 'PINN' }
    } as never;

    const request = store.loadSurface();
    expect(deferreds.surfaceCalls.at(-1)?.[1]).toBe('LightGBM');

    deferreds.surfaces.at(-1)!({ n_supports: 2, items: [{ cut_no: 1 }] });
    await request;
    expect(store.surfaceAlgorithm).toBe('LightGBM');
    expect(store.surface).toEqual({ n_supports: 2, items: [{ cut_no: 1 }] });
  });

  it('loadOpcStatus：切面后的旧响应被丢弃', async () => {
    const store = useScreenStore();
    store.faceId = 'face-a';
    const first = store.loadOpcStatus();
    store.faceId = 'face-b';                  // 直接换面（隔离 loadSurface/WS 的影响）
    const second = store.loadOpcStatus();

    deferreds.opc[0]({ face_id: 'face-a', connected: true });
    await first;
    await Promise.resolve();
    expect(store.opcStatus).toBeNull();       // A 面的状态不覆盖 B 面

    deferreds.opc[1]({ face_id: 'face-b', connected: false });
    await second;
    await Promise.resolve();
    expect(store.opcStatus).toMatchObject({ face_id: 'face-b' });
  });
});
