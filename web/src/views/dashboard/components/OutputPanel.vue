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
            <span v-if="!row.hasPrediction[column.algorithm]">暂无预测</span>
            <span v-else :class="row.levels[column.algorithm] ? levelClass(row.levels[column.algorithm]) : ''">
              {{ fmt(row.predicted[column.algorithm], 1) }} MPa
            </span>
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
import { currentCutNo, outputPanelSub } from '@/utils/panelTitle';
import { fmt, isValidPressure, levelByThreshold, levelClass } from '@/utils/format';

/**
 * 支架立柱压力数据表：
 * 实测取第 K 刀，预测取服务端下一刀（预测目标刀）的逐支架预测；
 * 选中算法没有下一刀预测时单元格显示“暂无预测”。
 * 通过标题右侧的分段按钮切换「实测 / 预测 / 全部」，不重新请求数据。
 */
type ViewMode = 'actual' | 'prediction' | 'both';

interface OutputRow {
  support: number;
  actual: number | null;
  predicted: Record<string, number | null>;
  /** 该算法是否有下一刀预测：没有时显示“暂无预测” */
  hasPrediction: Record<string, boolean>;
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

const isValid = (value: number | null | undefined) =>
  isValidPressure(value, HYDRAULIC.minValid, HYDRAULIC.maxValid);

/** 当前刀 K：与实测面板同一口径 */
const cutNo = computed(() => currentCutNo(store.liveReading, store.prediction, store.reading));

/** 下一刀预测曲线（按算法），与右上预测面板同源 */
const seriesByAlgorithm = computed(
  () => new Map(store.predictionSeries.map((series) => [series.algorithm, series]))
);

/** 预测列的算法集合：跟随面板勾选；勾选的算法没有下一刀预测时也保留列（显示“暂无预测”） */
const columnAlgorithms = computed<string[]>(() => {
  if (store.selectedAlgorithms.length) return [...store.selectedAlgorithms];
  const available = [...seriesByAlgorithm.value.keys()];
  return available.length ? available : [...store.algorithmOptions];
});

const multiple = computed(() => columnAlgorithms.value.length > 1);

const predictedColumns = computed(() =>
  showPrediction.value
    ? columnAlgorithms.value.map((name) => ({
      algorithm: name,
      label: multiple.value ? `预测${algorithmShort(name)}` : '预测'
    }))
    : []
);

const rows = computed<OutputRow[]>(() => {
  // 实测取第 K 刀：跳号后库内还没有第 K 刀时整列显示 —
  const hasCut = store.reading !== null && store.reading.cut_no === cutNo.value;
  const actualValues = hasCut ? (store.reading?.values ?? []) : [];
  const predicted: Record<string, (number | null)[]> = {};
  const hasPrediction: Record<string, boolean> = {};
  for (const name of columnAlgorithms.value) {
    const series = seriesByAlgorithm.value.get(name);
    predicted[name] = series?.values ?? [];
    hasPrediction[name] = Boolean(series);
  }
  const lengths = [store.nSupports, actualValues.length, ...Object.values(predicted).map((v) => v.length)];
  const count = Math.max(...lengths, 0);
  return Array.from({ length: count }, (_, index) => {
    const actualRaw = actualValues[index];
    const actual = isValid(actualRaw) ? (actualRaw as number) : null;
    const values: Record<string, number | null> = {};
    const levels: Record<string, number> = {};
    for (const name of columnAlgorithms.value) {
      const raw = predicted[name]?.[index] ?? null;
      const value = isValid(raw) ? (raw as number) : null;
      values[name] = value;
      levels[name] = value === null ? 0 : levelByThreshold(value, store.warnMpa, store.dangerMpa);
    }
    return {
      support: index + 1,
      actual,
      predicted: values,
      hasPrediction,
      actualLevel: actual === null ? 0 : levelByThreshold(actual, store.warnMpa, store.dangerMpa),
      levels
    };
  });
});

const subText = computed(() => {
  const head = outputPanelSub(cutNo.value, store.prediction);
  const versions = store.predictionSeries
    .map((series) => `${algorithmShort(series.algorithm)} ${series.version || '-'}`)
    .join(' · ');
  return versions ? `${head} · ${versions}` : head;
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
