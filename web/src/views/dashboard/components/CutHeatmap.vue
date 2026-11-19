<template>
  <div class="cut-heatmap">
    <div class="toolbar">
      <el-radio-group v-model="range" size="small">
        <el-radio-button v-for="h in HOURS" :key="h" :value="String(h)">{{ h }} 小时</el-radio-button>
        <el-radio-button value="custom">自定义</el-radio-button>
      </el-radio-group>
      <el-date-picker
        v-if="range === 'custom'"
        v-model="customRange"
        type="datetimerange"
        size="small"
        value-format="YYYY-MM-DD HH:mm:ss"
        start-placeholder="开始时间"
        end-placeholder="结束时间"
        class="range-picker"
      />
      <el-radio-group v-model="side" size="small">
        <el-radio-button value="left">左前立柱</el-radio-button>
        <el-radio-button value="right">右前立柱</el-radio-button>
      </el-radio-group>
      <el-button size="small" :loading="loading" @click="load">刷新</el-button>
      <span v-if="data && hint !== 'empty'" class="meta">
        所选 {{ shortTime(data.start) }} – {{ shortTime(data.end) }} · 每格 {{ data.bin_minutes }} 分钟
      </span>
    </div>
    <div class="chart-wrap">
      <div ref="chartEl" class="chart" :class="{ hidden: !showChart }"></div>
      <div v-if="loading && !data" class="overlay">正在读取分钟数据…</div>
      <div v-else-if="error" class="overlay err">{{ error }}</div>
      <div v-else-if="hint === 'empty'" class="overlay">该时段无 OPC 分钟数据</div>
    </div>
    <div v-if="!error && notice" class="notice">{{ notice }}</div>
    <div class="legend-note">
      低压（白/蓝）格沿工作面连成的往返轨迹即一刀；长时间红色为检修或停采。
      黑色竖线是系统识别的刀号，橙色虚线是标定跳号。
    </div>
  </div>
</template>

<script setup lang="ts">
import * as api from '@/api';
import type { OpcHeatmap } from '@/api/types';
import { useECharts } from '@/composables/useECharts';
import { addMinutesText, buildHeatmapOption, heatmapExtent, heatmapHint, shortTime } from '@/utils/cutHeatmap';

/**
 * 刀号标定辅助热力图：时间 × 支架号的压力云图，帮助操作人员数往返轨迹、核对刀号。
 * 只作参考，不会自动填刀号。缩放只在前端进行，要看更细就把时间窗口改小。
 */
const props = defineProps<{ faceId: string }>();

const HOURS = [24, 48, 72];
const MAX_SPAN_MS = 7 * 24 * 3600 * 1000;

const range = ref<string>('48');
const customRange = ref<[string, string] | null>(null);
const side = ref<'left' | 'right'>('left');
const data = ref<OpcHeatmap | null>(null);
const loading = ref(false);
const error = ref('');
const chartEl = ref<HTMLDivElement>();
const chart = useECharts(chartEl);

const hint = computed(() => heatmapHint(data.value));
const showChart = computed(() => Boolean(data.value) && !error.value && hint.value !== 'empty');

/** 有数据的时间片范围；窗口比实际采集长时，横轴只画这一段 */
const extent = computed(() => (data.value ? heatmapExtent(data.value) : null));
const cropped = computed(() => {
  if (!data.value || !extent.value) return false;
  return extent.value.from > 0 || extent.value.to < data.value.times.length - 1;
});
const dataRange = computed(() => {
  if (!data.value || !extent.value) return '';
  const { from, to } = extent.value;
  const end = addMinutesText(data.value.times[to], data.value.bin_minutes);
  return `${shortTime(data.value.times[from])} – ${shortTime(end)}`;
});
const notice = computed(() => {
  const parts: string[] = [];
  if (cropped.value) {
    parts.push(`所选时段只有 ${dataRange.value} 有 OPC 分钟数据，其余时间未采集，横轴已缩到这段，不是压力异常。`);
  }
  if (hint.value === 'sparse') parts.push('分钟数据不足，轨迹仅供参考。');
  return parts.join(' ');
});

function parseLocal(text: string): number {
  return new Date(text.replace(' ', 'T')).getTime();
}

let seq = 0;
async function load() {
  if (!props.faceId) return;
  const params: { hours?: number; start?: string; end?: string; side: 'left' | 'right' } = {
    side: side.value
  };
  if (range.value === 'custom') {
    const [start, end] = customRange.value ?? [];
    if (!start || !end) return;
    if (parseLocal(end) - parseLocal(start) > MAX_SPAN_MS) {
      error.value = '时间范围最长 7 天';
      data.value = null;
      return;
    }
    params.start = start;
    params.end = end;
  } else {
    params.hours = Number(range.value);
  }
  const mine = ++seq;
  loading.value = true;
  error.value = '';
  try {
    const result = await api.fetchOpcHeatmap(props.faceId, params);
    if (mine !== seq) return;
    data.value = result;
    await nextTick();
    draw();
  } catch (err) {
    if (mine !== seq) return;
    data.value = null;
    error.value = err instanceof Error ? err.message : '分钟数据读取失败';
  } finally {
    if (mine === seq) loading.value = false;
  }
}

function draw() {
  if (!data.value || hint.value === 'empty') {
    chart.clear();
    return;
  }
  chart.setOption(buildHeatmapOption(data.value), true);
  chart.resize();
}

// 切到“自定义”时先用当前窗口预填起止时间，操作人员在此基础上改
watch(range, (value) => {
  if (value === 'custom' && !customRange.value && data.value) {
    customRange.value = [data.value.start, data.value.end];
  }
});
watch([range, customRange, side, () => props.faceId], () => void load());
onMounted(() => void load());

defineExpose({ load });
</script>

<style scoped>
.cut-heatmap {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.range-picker {
  width: 340px;
}

.meta {
  margin-left: auto;
  color: #90caf9;
  font-size: 12px;
}

.chart-wrap {
  position: relative;
  height: 420px;
  border: 1px solid rgba(79, 195, 247, 0.2);
  border-radius: 4px;
  background: rgba(7, 15, 26, 0.6);
}

.chart {
  width: 100%;
  height: 100%;
}

.chart.hidden {
  visibility: hidden;
}

.overlay {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #8a94a6;
  font-size: 13px;
}

.overlay.err {
  color: #f56c6c;
}

.notice {
  padding: 4px 8px;
  border: 1px solid rgba(255, 179, 0, 0.45);
  border-radius: 4px;
  background: rgba(255, 179, 0, 0.12);
  color: #ffcc80;
  font-size: 12px;
}

.legend-note {
  color: #9aa7ba;
  font-size: 12px;
  line-height: 1.5;
}
</style>
