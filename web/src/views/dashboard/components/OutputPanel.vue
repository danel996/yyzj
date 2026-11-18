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
          min-width="86"
        >
          <template #default="{ row }">
            {{ diffText(row.diff[column.algorithm], row.noPrediction[column.algorithm]) }}
          </template>
        </el-table-column>
      </el-table>
    </div>
  </ModulePanel>
</template>

<script setup lang="ts">
import ModulePanel from '@/components/ModulePanel.vue';
import * as api from '@/api';
import type { CutPredictions } from '@/api/types';
import { HYDRAULIC, algorithmShort } from '@/constants/screen';
import { useScreenStore } from '@/store/modules/screen';
import { currentCutNo, outputPanelSub } from '@/utils/panelTitle';
import { fmt, isValidPressure, levelByThreshold, levelClass } from '@/utils/format';

/**
 * 支架立柱压力数据表（T7 同一刀对比）：
 * 实测取第 K 刀，预测取当初对第 K 刀做的预测（/predictions/{K}），偏差 = 预测 − 实测。
 * 第 K 刀没有预测（刚标定跳号、刚导入历史）时偏差列显示“该刀无预测”；
 * 第 K+1 刀的预测只在预测面板显示。
 * 通过标题右侧的分段按钮切换「实测 / 预测 / 全部」，不重新请求数据。
 */
type ViewMode = 'actual' | 'prediction' | 'both';

interface OutputRow {
  support: number;
  actual: number | null;
  predicted: Record<string, number | null>;
  /** 偏差（预测 − 实测）；该算法对第 K 刀没有预测时为 null 并由 noPrediction 标记 */
  diff: Record<string, number | null>;
  /** 每列“该刀无预测”标记：有预测但缺实测时显示 —，而不是误写“无预测” */
  noPrediction: Record<string, boolean>;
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

/** 当前刀 K：与实测面板同一口径 */
const cutNo = computed(() => currentCutNo(store.liveReading, store.prediction, store.reading));

/** 当初对第 K 刀做的预测（按算法）；K 变化时重拉 */
const cutPredictions = ref<CutPredictions['algorithms']>({});

watch(
  cutNo,
  async (value) => {
    if (value === null) {
      cutPredictions.value = {};
      return;
    }
    try {
      const result = await api.fetchCutPredictions(value);
      cutPredictions.value = result.algorithms ?? {};
    } catch {
      cutPredictions.value = {};    // 拉不到按“该刀无预测”处理，不阻塞表格
    }
  },
  { immediate: true }
);

/** 预测列的算法集合：跟随面板勾选；勾选的算法对第 K 刀没有预测时也保留列（显示“该刀无预测”） */
const columnAlgorithms = computed<string[]>(() => {
  if (store.selectedAlgorithms.length) return [...store.selectedAlgorithms];
  const available = Object.keys(cutPredictions.value);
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

/** 偏差列名统一叫“偏差”（T13） */
const diffColumns = computed(() => {
  if (!showBoth.value || !columnAlgorithms.value.length) return [];
  return columnAlgorithms.value.map((name) => ({
    algorithm: name,
    label: multiple.value ? `偏差${algorithmShort(name)}` : '偏差'
  }));
});

const rows = computed<OutputRow[]>(() => {
  // 实测取第 K 刀：跳号后库内还没有第 K 刀时整列显示 —
  const hasCut = store.reading !== null && store.reading.cut_no === cutNo.value;
  const actualValues = hasCut ? (store.reading?.values ?? []) : [];
  const predicted: Record<string, (number | null)[]> = {};
  const noPrediction: Record<string, boolean> = {};
  for (const name of columnAlgorithms.value) {
    const entry = cutPredictions.value[name];
    predicted[name] = entry?.values ?? [];
    noPrediction[name] = !entry;
  }
  const lengths = [store.nSupports, actualValues.length, ...Object.values(predicted).map((v) => v.length)];
  const count = Math.max(...lengths, 0);
  return Array.from({ length: count }, (_, index) => {
    const actualRaw = actualValues[index];
    const actual = isValid(actualRaw) ? (actualRaw as number) : null;
    const values: Record<string, number | null> = {};
    const diffs: Record<string, number | null> = {};
    const levels: Record<string, number> = {};
    for (const name of columnAlgorithms.value) {
      const raw = predicted[name]?.[index] ?? null;
      const value = isValid(raw) ? (raw as number) : null;
      values[name] = value;
      // 偏差统一为“预测 − 实测”（T13）：正值表示预测偏高
      diffs[name] = actual !== null && value !== null ? value - actual : null;
      levels[name] = value === null ? 0 : levelByThreshold(value, store.warnMpa, store.dangerMpa);
    }
    return {
      support: index + 1,
      actual,
      predicted: values,
      diff: diffs,
      noPrediction,
      actualLevel: actual === null ? 0 : levelByThreshold(actual, store.warnMpa, store.dangerMpa),
      levels
    };
  });
});

function diffText(value: number | null | undefined, noPrediction: boolean): string {
  if (noPrediction) return '该刀无预测';
  return value === null || value === undefined ? '—' : `${value > 0 ? '+' : ''}${fmt(value, 1)} MPa`;
}

/** 表头角标（T9）：第 K 刀自己的编号状态 */
const cutNumbering = computed<'confirmed' | 'inferred' | null>(() => {
  if (store.liveReading?.numbering) return store.liveReading.numbering;
  if (store.reading && store.reading.cut_no === cutNo.value) return store.reading.numbering ?? null;
  return null;
});

const subText = computed(() => {
  const head = outputPanelSub(cutNo.value, cutNumbering.value);
  const versions = Object.entries(cutPredictions.value)
    .map(([name, entry]) => `${algorithmShort(name)} ${entry.model_version ?? '-'}`)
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
