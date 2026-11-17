<template>
  <ModulePanel title="支架立柱压力数据表">
    <template #actions>
      <el-segmented v-model="viewMode" :options="VIEW_OPTIONS" size="small" />
    </template>

    <div class="output-meta">{{ subText }}</div>
    <div class="output-wrap">
      <el-table
        :data="rows"
        height="100%"
        size="small"
        class="output-table"
        empty-text="等待服务端数据…"
      >
        <el-table-column prop="support" label="支架" width="52" />
        <el-table-column v-if="showActual" label="实测" min-width="80">
          <template #default="{ row }">
            <span :class="row.actualLevel ? levelClass(row.actualLevel) : ''">{{ fmt(row.actual, 1) }} MPa</span>
          </template>
        </el-table-column>
        <el-table-column
          v-for="column in predictedColumns"
          :key="`p-${column.algorithm}`"
          :label="column.label"
          min-width="86"
        >
          <template #default="{ row }">
            <span :class="row.levels[column.algorithm] ? levelClass(row.levels[column.algorithm]) : ''">
              {{ fmt(row.predicted[column.algorithm], 1) }} MPa
            </span>
          </template>
        </el-table-column>
        <el-table-column
          v-for="column in diffColumns"
          :key="`d-${column.algorithm}`"
          :label="column.label"
          min-width="80"
        >
          <template #default="{ row }">
            {{ diffText(row.diff[column.algorithm]) }}
          </template>
        </el-table-column>
      </el-table>
    </div>
  </ModulePanel>
</template>

<script setup lang="ts">
import ModulePanel from '@/components/ModulePanel.vue';
import { HYDRAULIC, algorithmShort } from '@/constants/screen';
import { useScreenStore } from '@/store/modules/screen';
import { fmt, isValidPressure, levelByThreshold, levelClass } from '@/utils/format';

/**
 * 支架立柱压力数据表：实时列出每个支架的上一刀实测压力和下一刀预测压力。
 * 通过标题右侧的分段按钮切换「实测 / 预测 / 全部」，不重新请求数据。
 * 勾选多个算法时按算法追加预测列与差值列；单算法时外观与改造前一致。
 */
type ViewMode = 'actual' | 'prediction' | 'both';

interface OutputRow {
  support: number;
  actual: number | null;
  predicted: Record<string, number | null>;
  diff: Record<string, number | null>;
  actualLevel: number;
  levels: Record<string, number>;
}

const VIEW_OPTIONS = [
  { label: '实测', value: 'actual' },
  { label: '预测', value: 'prediction' },
  { label: '全部', value: 'both' }
];

const store = useScreenStore();
const viewMode = ref<ViewMode>('both');
const showActual = computed(() => viewMode.value !== 'prediction');
const showPrediction = computed(() => viewMode.value !== 'actual');
const showBoth = computed(() => viewMode.value === 'both');

const isValid = (value: number | null | undefined) =>
  isValidPressure(value, HYDRAULIC.minValid, HYDRAULIC.maxValid);

/** 面板勾选的算法曲线（顺序与面板一致）；没有 series 的旧服务端会回退到主算法 */
const series = computed(() => store.predictionSeries);
const multiple = computed(() => series.value.length > 1);

const predictedColumns = computed(() =>
  showPrediction.value
    ? series.value.map((s) => ({ algorithm: s.algorithm, label: algorithmShort(s.algorithm) }))
    : []
);

const diffColumns = computed(() => {
  if (!showBoth.value || !series.value.length) return [];
  return series.value.map((s) => ({
    algorithm: s.algorithm,
    label: multiple.value ? `差值${algorithmShort(s.algorithm)}` : '差值'
  }));
});

const rows = computed<OutputRow[]>(() => {
  const actualValues = store.reading?.values ?? [];
  const predicted: Record<string, (number | null)[]> = {};
  series.value.forEach((s) => {
    predicted[s.algorithm] = s.values;
  });
  const lengths = [store.nSupports, actualValues.length, ...Object.values(predicted).map((v) => v.length)];
  const count = Math.max(...lengths, 0);
  return Array.from({ length: count }, (_, index) => {
    const actualRaw = actualValues[index];
    const actual = isValid(actualRaw) ? (actualRaw as number) : null;
    const values: Record<string, number | null> = {};
    const diffs: Record<string, number | null> = {};
    const levels: Record<string, number> = {};
    for (const s of series.value) {
      const raw = predicted[s.algorithm]?.[index] ?? null;
      const value = isValid(raw) ? (raw as number) : null;
      values[s.algorithm] = value;
      diffs[s.algorithm] = actual !== null && value !== null ? value - actual : null;
      levels[s.algorithm] = value === null ? 0 : levelByThreshold(value, store.warnMpa, store.dangerMpa);
    }
    return {
      support: index + 1,
      actual,
      predicted: values,
      diff: diffs,
      actualLevel: actual === null ? 0 : levelByThreshold(actual, store.warnMpa, store.dangerMpa),
      levels
    };
  });
});

function diffText(value: number | null | undefined): string {
  return value === null || value === undefined ? '—' : `${value > 0 ? '+' : ''}${fmt(value, 1)} MPa`;
}

const subText = computed(() => {
  const actualCut = store.reading ? `#${store.reading.cut_no} 实测` : '实测等待';
  const predictionCut = store.prediction ? `#${store.prediction.target_cut} 预测` : '预测等待';
  const inferred = store.reading?.numbering === 'inferred' ? ' · 刀号推断中' : '';
  const shown = series.value.map((s) => `${algorithmShort(s.algorithm)} ${s.version}`).join(' · ');
  return `${actualCut} · ${predictionCut}${inferred}${shown ? ` · ${shown}` : ''}`;
});
</script>

<style scoped>
.output-wrap {
  flex: 1;
  min-height: 0;
  display: flex;
}

.output-meta {
  flex-shrink: 0;
  margin-bottom: 4px;
  font-size: 10px;
  color: #90caf9;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.output-table {
  width: 100%;
  height: 100%;
}

.output-table :deep(.el-table__cell .cell) {
  white-space: nowrap;
  word-break: keep-all;
  padding: 0 4px;
}
</style>
