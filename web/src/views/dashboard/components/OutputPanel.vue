<template>
  <ModulePanel title="输出">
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
        <el-table-column v-if="showPrediction" label="预测" min-width="80">
          <template #default="{ row }">
            <span :class="row.predictedLevel ? levelClass(row.predictedLevel) : ''">{{ fmt(row.predicted, 1) }} MPa</span>
          </template>
        </el-table-column>
        <el-table-column v-if="showBoth" label="差值" min-width="76">
          <template #default="{ row }">
            {{ row.diff === null ? '—' : `${row.diff > 0 ? '+' : ''}${fmt(row.diff, 1)} MPa` }}
          </template>
        </el-table-column>
      </el-table>
    </div>
  </ModulePanel>
</template>

<script setup lang="ts">
import ModulePanel from '@/components/ModulePanel.vue';
import { HYDRAULIC } from '@/constants/screen';
import { useScreenStore } from '@/store/modules/screen';
import { fmt, isValidPressure, levelByThreshold, levelClass } from '@/utils/format';

/**
 * 输出面板：实时列出每个支架的上一刀实测压力和下一刀预测压力。
 * 通过标题右侧的分段按钮切换「实测 / 预测 / 全部」，不重新请求数据。
 */
type ViewMode = 'actual' | 'prediction' | 'both';

interface OutputRow {
  support: number;
  actual: number | null;
  predicted: number | null;
  diff: number | null;
  actualLevel: number;
  predictedLevel: number;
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

const rows = computed<OutputRow[]>(() => {
  const actualValues = store.reading?.values ?? [];
  const predictedValues = store.prediction?.values ?? [];
  const count = Math.max(store.nSupports, actualValues.length, predictedValues.length);
  return Array.from({ length: count }, (_, index) => {
    const actualRaw = actualValues[index];
    const predictedRaw = predictedValues[index];
    const actual = isValid(actualRaw) ? (actualRaw as number) : null;
    const predicted = isValid(predictedRaw) ? (predictedRaw as number) : null;
    const diff = actual !== null && predicted !== null ? predicted - actual : null;
    return {
      support: index + 1,
      actual,
      predicted,
      diff,
      actualLevel: actual === null ? 0 : levelByThreshold(actual, store.warnMpa, store.dangerMpa),
      predictedLevel: predicted === null ? 0 : levelByThreshold(predicted, store.warnMpa, store.dangerMpa)
    };
  });
});

const subText = computed(() => {
  const actualCut = store.reading ? `#${store.reading.cut_no} 实测` : '实测等待';
  const predictionCut = store.prediction ? `#${store.prediction.target_cut} 预测` : '预测等待';
  return `${actualCut} · ${predictionCut}`;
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
