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
      <div v-else-if="hint === 'empty' && !hasCorrections" class="overlay">该时段无 OPC 分钟数据</div>
    </div>
    <div v-if="!error && notice" class="notice">{{ notice }}</div>
    <div v-if="!error && decisionText" class="decision">{{ decisionText }}</div>
    <div class="legend-note">
      低压（白/蓝）格沿工作面连成的往返轨迹即一刀；长时间红色为检修或停采。
      灰色底带 = 整面压力都低于 {{ lowMpaText }} MPa（停机或无有效读数），不是一刀。
      黑色校正实线与图顶刀号是校正后的时间位置；校正范围内原有刀号线已替换。
      范围外保留黑色识别线和橙色标定线。悬停校正线或图顶刻度可查看时间与累计刀数。
    </div>
  </div>
</template>

<script setup lang="ts">
import * as api from '@/api';
import type { OpcHeatmap } from '@/api/types';
import { useECharts } from '@/composables/useECharts';
import {
  addMinutesText,
  buildHeatmapOption,
  durationText,
  heatmapExtent,
  heatmapDisplayExtent,
  heatmapHint,
  interruptionRanges,
  lowMpa,
  rangesMinutes,
  shortTime,
  stalledRanges
} from '@/utils/cutHeatmap';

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
const decisions = ref<Array<Record<string, any>>>([]);
const loading = ref(false);
const error = ref('');
const chartEl = ref<HTMLDivElement>();
const chart = useECharts(chartEl);

const hint = computed(() => heatmapHint(data.value));
const hasCorrections = computed(() => Boolean(data.value?.corrections?.length));
const showChart = computed(() => Boolean(data.value) && !error.value && (hint.value !== 'empty' || hasCorrections.value));

/** 有数据的时间片范围；窗口比实际采集长时，横轴只画这一段 */
const extent = computed(() => (data.value ? heatmapExtent(data.value) : null));
const cropped = computed(() => {
  if (!data.value) return false;
  const display = heatmapDisplayExtent(data.value);
  return Boolean(display && (display.from > 0 || display.to < data.value.times.length - 1));
});
const dataRange = computed(() => {
  if (!data.value || !extent.value) return '';
  const { from, to } = extent.value;
  const end = addMinutesText(data.value.times[to], data.value.bin_minutes);
  return `${shortTime(data.value.times[from])} – ${shortTime(end)}`;
});
const lowMpaText = computed(() => (data.value ? lowMpa(data.value) : 5));
const stoppedBands = computed(() => (data.value ? stalledRanges(data.value) : []));
const interruptedBands = computed(() => (data.value ? interruptionRanges(data.value) : []));
const notice = computed(() => {
  const parts: string[] = [];
  if (cropped.value) {
    if (extent.value) parts.push(hasCorrections.value
      ? `所选时段只有 ${dataRange.value} 有 OPC 分钟数据；横轴同时保留刀数校正锚点，无压力的时段留空。`
      : `所选时段只有 ${dataRange.value} 有 OPC 分钟数据，其余时间未采集，横轴已缩到这段，不是压力异常。`);
  }
  if (hasCorrections.value) parts.push(`已按 ${data.value!.corrections!.length} 个校正点显示标识线，范围内旧刀号线已替换。`);
  if (hint.value === 'empty' && hasCorrections.value) parts.push('该时段无 OPC 分钟数据，仅显示刀数校正锚点。');
  if (data.value && stoppedBands.value.length) {
    const minutes = rangesMinutes(stoppedBands.value, data.value.bin_minutes);
    parts.push(`其中 ${stoppedBands.value.length} 段（${durationText(minutes)}）整面压力都低于 `
      + `${lowMpaText.value} MPa，按“停机或无有效读数”画成灰色底带，不是低压轨迹。`);
  }
  if (data.value && interruptedBands.value.length) {
    const minutes = rangesMinutes(interruptedBands.value, data.value.bin_minutes);
    parts.push(`另有 ${interruptedBands.value.length} 段（${durationText(minutes)}）没有采到分钟数据，图中留空。`);
  }
  if (hint.value === 'sparse') parts.push('分钟数据不足，轨迹仅供参考。');
  return parts.join(' ');
});
/** 最近一次判刀状态：解释“为什么刀号不动”，比只显示一个刀号有用 */
const decisionText = computed(() => {
  const last = decisions.value[decisions.value.length - 1];
  if (!last) return '';
  const parts: string[] = [];
  if (last['判断时间']) parts.push(`最近一次判刀 ${shortTime(String(last['判断时间']))}`);
  if (last['活动概率'] !== null && last['活动概率'] !== undefined) {
    parts.push(`活动概率 ${Number(last['活动概率']).toFixed(2)}`);
  }
  if (last['有效支架比例'] !== null && last['有效支架比例'] !== undefined) {
    parts.push(`有效支架 ${(Number(last['有效支架比例']) * 100).toFixed(0)}%`);
  }
  if (last['状态']) parts.push(`状态：${last['状态']}`);
  return parts.join(' · ');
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
    await loadDecisions(mine);
  } catch (err) {
    if (mine !== seq) return;
    data.value = null;
    error.value = err instanceof Error ? err.message : '分钟数据读取失败';
  } finally {
    if (mine === seq) loading.value = false;
  }
}

/** 判刀状态只用于解释“为什么不跳刀”，取不到不影响看图 */
async function loadDecisions(mine: number) {
  try {
    const result = await api.fetchOpcDecisions(props.faceId, 20);
    if (mine !== seq) return;
    decisions.value = (result.items ?? []) as Array<Record<string, any>>;
  } catch {
    decisions.value = [];
  }
}

function draw() {
  if (!data.value || !showChart.value) {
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

.decision {
  color: #90caf9;
  font-size: 12px;
  line-height: 1.5;
}

.legend-note {
  color: #9aa7ba;
  font-size: 12px;
  line-height: 1.5;
}
</style>
