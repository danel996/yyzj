<template>
  <el-dialog
    v-model="visible"
    class="screen-dialog model-dialog"
    title="模型管理"
    width="880px"
    :close-on-click-modal="false"
    @open="handleOpen"
    @close="handleClose"
  >
    <div class="dialog-inner">
      <!-- 数据源 / 在线版本与实测 MAE / 训练陈旧度：原顶栏状态，迁入设置对话框 -->
      <div class="dialog-status">
        <span class="srv-chip" title="数据来源：仿真 / 现场">数据源 <b>{{ sourceText }}</b></span>
        <span class="srv-chip" title="当前在线版本与最近 30 刀实测误差">
          <b>{{ modelText }}</b>
          <template v-if="maeText"> · 实测MAE <b>{{ maeText }}</b></template>
        </span>
        <span
          v-if="staleness"
          class="srv-chip stale-chip"
          :class="staleness.className"
          :title="staleness.title"
        >
          训练陈旧度 <b>{{ staleness.text }}</b>
        </span>
      </div>

      <div class="dialog-row">
        <span>审核模式</span>
        <el-select v-model="form.review_mode" style="width: 260px" @change="handleReviewModeChange">
          <el-option v-for="(label, value) in REVIEW_MODE_TEXT" :key="value" :label="label" :value="value" />
        </el-select>
      </div>

      <div class="dialog-row">
        <span>每</span>
        <el-input-number
          v-model="form.train_every_n_cuts"
          :min="1"
          :max="1000"
          controls-position="right"
          style="width: 100px"
        />
        <span>刀自动训练</span>
      </div>

      <div class="dialog-row">
        <span>上线门槛</span>
        <span>挑战者 MAE ≤ 当前冠军的</span>
        <el-input-number
          v-model="championRatioPercent"
          :min="100"
          :max="200"
          :precision="0"
          controls-position="right"
          style="width: 88px"
          title="挑战者 MAE 相对当前冠军 MAE 的上限；120% 表示最多差 20%，100% 表示不能比当前差"
        />
        <span>% ；≤ 沿用上一刀基线的</span>
        <el-input-number
          v-model="baselineRatioPercent"
          :min="0"
          :max="200"
          :precision="0"
          controls-position="right"
          style="width: 88px"
          title="挑战者 MAE 相对 persistence 基线的上限；100% 表示不差于基线，110% 表示允许比基线差 10%"
        />
        <span>%</span>
      </div>

      <div class="dialog-row threshold-hint">
        <span>数值越大越容易通过：100% = 与参照持平；小于 100% = 必须更好；大于 100% = 允许更差。</span>
      </div>
      <div class="dialog-row threshold-hint">
        <span>数据质量差时建议 120% / 110%；恢复后收紧到 100% / 97%。验证 MAE 越低越好：同时低于当前版本与基线才是真提升；介于两者之间按门槛放行；高于两者属质量回退，仅临时放宽。</span>
      </div>

      <div class="dialog-row">
        <span>预警</span>
        <el-input-number
          v-model="form.warn_mpa"
          :step="0.5"
          :precision="1"
          controls-position="right"
          style="width: 100px"
        />
        <span>MPa</span>
        <span>危险</span>
        <el-input-number
          v-model="form.danger_mpa"
          :step="0.5"
          :precision="1"
          controls-position="right"
          style="width: 100px"
        />
        <span>MPa</span>
        <el-button type="success" plain @click="handleSaveSettings">保存设置</el-button>
      </div>

      <div class="dialog-row">
        <el-button @click="handleTrain('finetune')">立即增量训练</el-button>
        <el-button @click="handleTrain('full')">立即全量训练</el-button>
        <span class="train-target" title="训练按钮作用的算法：版本列表选了某个算法就训练它，选“全部”时训练全部已启用算法">
          训练对象 <b>{{ trainTarget ? algorithmShortText(trainTarget) : '全部启用算法' }}</b>
        </span>
        <span class="train-state">{{ trainState }}</span>
      </div>

      <!-- 四个算法的版本混在一个列表里很容易上线错：按算法筛选，并在“算法”列明示 -->
      <div class="dialog-row version-filter">
        <span>版本列表</span>
        <el-radio-group v-model="algorithmFilter" size="small" @change="page = 1">
          <el-radio-button value="">全部</el-radio-button>
          <el-radio-button v-for="name in algorithmOptions" :key="name" :value="name">
            {{ algorithmShortText(name) }}
          </el-radio-button>
        </el-radio-group>
      </div>

      <!-- 版本列表在对话框内滚动：遮罩模式下不能操作大屏，也不能切面 -->
      <div class="dialog-list">
        <el-table :data="pageRows" height="300" size="small" empty-text="暂无版本" class="model-table">
          <el-table-column prop="version" label="版本" width="66" />
          <el-table-column label="算法" min-width="84">
            <template #default="{ row }">{{ algorithmShortText(versionAlgorithm(asVersion(row))) }}</template>
          </el-table-column>
          <el-table-column label="状态" min-width="74">
            <template #default="{ row }">
              <el-tag :type="modelTagType(row.status)" size="small">{{ modelStatusText(row.status) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="方式" min-width="70">
            <template #default="{ row }">{{ trainModeText(row.mode) }}</template>
          </el-table-column>
          <el-table-column label="训练刀号" min-width="90">
            <template #default="{ row }">{{ row.train_from_cut }}–{{ row.train_to_cut }}</template>
          </el-table-column>
          <el-table-column label="验证MAE" min-width="86">
            <template #default="{ row }">{{ fmt(row.metrics?.holdout_mae) }}</template>
          </el-table-column>
          <el-table-column label="原版本MAE" min-width="96">
            <template #default="{ row }">{{ fmt(row.metrics?.champion_mae) }}</template>
          </el-table-column>
          <el-table-column label="基线MAE" min-width="86">
            <template #default="{ row }">{{ fmt(row.metrics?.baseline_mae) }}</template>
          </el-table-column>
          <el-table-column label="数据" min-width="62">
            <template #default="{ row }">{{ row.includes_sim ? '含仿真' : '真实' }}</template>
          </el-table-column>
          <el-table-column label="时间" min-width="100">
            <template #default="{ row }">{{ (row.created_at || '').slice(5, 16) }}</template>
          </el-table-column>
          <el-table-column label="操作" min-width="60">
            <template #default="{ row }">
              <el-button
                v-if="row.status === 'candidate' || row.status === 'archived'"
                link
                type="primary"
                @click="handleActivate(asVersion(row))"
              >
                上线
              </el-button>
            </template>
          </el-table-column>
        </el-table>
        <el-pagination
          v-if="filteredModels.length > MODEL_PAGE_SIZE"
          v-model:current-page="page"
          class="model-pager"
          size="small"
          background
          layout="prev, pager, next, total"
          :page-size="MODEL_PAGE_SIZE"
          :total="filteredModels.length"
        />
      </div>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus';
import { activateModel, fetchModels, fetchTrainRequests, requestTrain } from '@/api';
import type { ModelStatus, ModelVersion, ReviewMode, Settings, TrainMode, TrainRequest } from '@/api/types';
import { MODEL_STATUS_TEXT, MODEL_TAG, REVIEW_MODE_TEXT, TRAIN_MODE_TEXT, sortAlgorithms } from '@/constants/screen';
import { useScreenStore } from '@/store/modules/screen';
import { fmt } from '@/utils/format';
import {
  MODEL_PAGE_SIZE,
  activateMessage,
  algorithmShortText,
  algorithmsIn,
  clampPage,
  filterByAlgorithm,
  paginate,
  versionAlgorithm
} from '@/utils/modelVersions';

/** 模型管理对话框（原抽屉，T19 改为遮罩模式）：由顶栏“设置 → 模型管理”打开。
 *  打开时不能操作大屏、不能切面；关闭时没点“保存设置”的修改丢弃。 */
const store = useScreenStore();
const visible = ref(false);
const models = ref<ModelVersion[]>([]);
const lastRequest = ref<TrainRequest | null>(null);
/** 版本列表的算法筛选；空字符串 = 全部 */
const algorithmFilter = ref('');
const page = ref(1);
const algorithmOptions = computed(() => algorithmsIn(models.value));
const filteredModels = computed(() => filterByAlgorithm(models.value, algorithmFilter.value));
const pageRows = computed(() => paginate(filteredModels.value, page.value));
/** 训练按钮的作用对象：列表选了算法就训练它，否则训练全部已启用算法 */
const trainTarget = computed(() => algorithmFilter.value);
const form = reactive<Settings>({ ...store.settings });

/** 门槛按“挑战者 MAE 占参照 MAE 的百分比”展示；保存时换算回 0–1 比例。 */
const championRatioPercent = computed({
  get: () => Math.round((1 + (form.promote_tolerance ?? 0.20)) * 100),
  set: (value: number | undefined) => { form.promote_tolerance = (value ?? 120) / 100 - 1; }
});
const baselineRatioPercent = computed({
  get: () => Math.round((1 - (form.baseline_margin ?? -0.10)) * 100),
  set: (value: number | undefined) => { form.baseline_margin = 1 - (value ?? 110) / 100; }
});

const sourceText = computed(() => {
  const source = store.source;
  if (source === 'sim') return '仿真';
  if (source === 'remote') return '现场';
  if (source === 'real') return '历史';
  return source || '-';
});

const maeText = computed(() => {
  const mae = store.liveMae?.mae;
  return mae === null || mae === undefined ? '' : `${fmt(mae)} / 基线 ${fmt(store.liveMae?.baseline_mae)}`;
});

/** 各算法状态按固定顺序排列（PINN 最后），不依赖服务端 JSON 键序 */
function sortedAlgorithmEntries() {
  const all = store.algorithms || {};
  return sortAlgorithms(Object.keys(all)).map((name) => [name, all[name]] as const);
}

/** 在线版本：算法名 + 版本（RF_LSTM v0008） */
const modelText = computed(() => {
  const entries = sortedAlgorithmEntries();
  if (entries.length) {
    return entries.map(([name, status]) => `${name} ${status?.version ?? '未加载'}`).join(' · ');
  }
  return store.model?.version ?? '未加载';
});

function formatAge(hours: number): string {
  if (hours < 1) return `${Math.max(1, Math.round(hours * 60))} 分钟`;
  if (hours < 48) return `${hours.toFixed(1)} 小时`;
  return `${(hours / 24).toFixed(1)} 天`;
}

function describeStaleness(age: number | null, behind: number | null) {
  const level =
    (age !== null && age > 168) || (behind !== null && behind > 150)
      ? 2
      : (age !== null && age > 48) || (behind !== null && behind > 60)
        ? 1
        : 0;
  // 胶囊本身已写“训练陈旧度”，这里不再重复“训练”二字
  const ageText = age === null ? '训练时间未知' : `${formatAge(age)}前`;
  const behindText = behind === null ? '落后刀数未知' : `落后 ${behind} 刀`;
  return {
    level,
    short: `${ageText} · ${behindText}`,
    title:
      `距上次训练：${age === null ? '未知' : formatAge(age)}；落后最新刀：${behind ?? '未知'} 刀。` +
      '超过 48 小时或 60 刀显示黄色，超过 7 天或 150 刀显示红色。'
  };
}

/** 训练陈旧度：训练静默停摆时，版本号和预测曲线都可能看起来正常，必须有独立指示。
 *  多个算法时取最陈旧的一条作为提示，悬停可看各自明细。 */
const staleness = computed(() => {
  const entries = sortedAlgorithmEntries().filter(([, status]) => status?.version);
  if (!entries.length) {
    const m = store.model;
    if (!m) return null;
    const d = describeStaleness(m.age_hours ?? null, m.behind_cuts ?? null);
    return { text: d.short, level: d.level, className: d.level === 2 ? 'danger' : d.level === 1 ? 'warn' : '', title: d.title };
  }
  const items = entries.map(([name, status]) => ({
    name,
    ...describeStaleness(status.age_hours ?? null, status.behind_cuts ?? null)
  }));
  const worst = items.reduce((a, b) => (b.level > a.level ? b : a), items[0]);
  return {
    text: worst.short,
    level: worst.level,
    className: worst.level === 2 ? 'danger' : worst.level === 1 ? 'warn' : '',
    title: items.map((item) => `${item.name}：${item.title}`).join('\n')
  };
});

/** el-table 的插槽行是宽松类型，进入业务函数前明确为 ModelVersion */
const asVersion = (row: unknown) => row as ModelVersion;
const modelTagType = (status: string) => MODEL_TAG[status as ModelStatus] ?? 'info';
const modelStatusText = (status: string) => MODEL_STATUS_TEXT[status as ModelStatus] ?? status;
const trainModeText = (mode: string) => TRAIN_MODE_TEXT[mode as TrainMode] ?? mode;
const trainState = computed(() => {
  if (store.trainMessage) return store.trainMessage;
  const request = lastRequest.value;
  if (!request) return '';
  return `最近请求 #${request.id} ${request.mode} ${request.status}${request.message ? `：${request.message}` : ''}`;
});

function notifyError(error: unknown) {
  ElMessage.error((error as Error).message || '操作失败');
}

async function act(fn: () => Promise<unknown>, okText: string) {
  try {
    await fn();
    ElMessage.success(okText);
  } catch (error) {
    notifyError(error);
  }
}

function fillSettings() {
  const s = store.settings;
  form.review_mode = s.review_mode;
  form.train_every_n_cuts = s.train_every_n_cuts;
  form.promote_tolerance = s.promote_tolerance ?? 0.20;
  form.baseline_margin = s.baseline_margin ?? -0.10;
  form.warn_mpa = s.warn_mpa;
  form.danger_mpa = s.danger_mpa;
}

async function loadModels() {
  try {
    const [list, requests] = await Promise.all([fetchModels(), fetchTrainRequests()]);
    models.value = list.items;
    // 筛选的算法已不在列表里（切面后）或页码越界时回到有效状态
    if (algorithmFilter.value && !algorithmsIn(list.items).includes(algorithmFilter.value)) algorithmFilter.value = '';
    page.value = clampPage(page.value, filterByAlgorithm(list.items, algorithmFilter.value).length);
    lastRequest.value = requests[0] ?? null;
  } catch (error) {
    notifyError(error);
  }
}

/** 审核模式是全局设置，由设置对话框保存；审核抽屉只读展示 */
async function handleReviewModeChange(value: ReviewMode) {
  await act(async () => {
    await store.saveSettings({ review_mode: value });
  }, '审核模式已保存');
}

async function handleSaveSettings() {
  await act(
    () =>
      store.saveSettings({
        train_every_n_cuts: form.train_every_n_cuts,
        promote_tolerance: form.promote_tolerance ?? 0.20,
        baseline_margin: form.baseline_margin ?? -0.10,
        warn_mpa: form.warn_mpa,
        danger_mpa: form.danger_mpa
      }),
    '设置已保存'
  );
}

async function handleTrain(mode: TrainMode) {
  // 未指定 algorithm 时后端训练全部已启用算法；版本列表筛选则只训练该算法
  const algorithm = trainTarget.value || undefined;
  await act(async () => {
    await requestTrain(mode, algorithm);
    await loadModels();
  }, '训练请求已提交（需运行训练器 pixi run trainer）');
}

async function handleActivate(row: ModelVersion) {
  const version = row.version;
  try {
    await ElMessageBox.confirm(activateMessage(row, models.value), '模型上线', {
      type: 'warning',
      confirmButtonText: '确认上线',
      cancelButtonText: '取消'
    });
  } catch {
    return;
  }
  await act(async () => {
    await activateModel(version);
    await loadModels();
  }, `${algorithmShortText(versionAlgorithm(row))} ${version} 已上线`);
}

function open() {
  visible.value = true;
}

function close() {
  visible.value = false;
}

function toggle() {
  if (visible.value) close();
  else open();
}

function handleOpen() {
  fillSettings();
  void loadModels();
}

/** 关闭时没点“保存设置”的修改丢弃：表单恢复为服务端当前设置 */
function handleClose() {
  fillSettings();
}

watch(
  () => store.settings,
  () => fillSettings(),
  { deep: true }
);

watch(
  () => store.modelTick,
  () => {
    if (visible.value) void loadModels();
  }
);

defineExpose({ open, close, toggle });
</script>

<style scoped>
.dialog-inner {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-height: 0;
}

.dialog-status {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  flex-shrink: 0;
}

/* 训练陈旧度：黄色提醒，红色表示训练很可能已静默停摆 */
.stale-chip.warn {
  color: var(--screen-warn);
  border-color: var(--screen-warn);
  background: rgba(255, 145, 0, 0.12);
}

.stale-chip.danger {
  color: var(--screen-danger);
  border-color: var(--screen-danger);
  background: rgba(255, 23, 68, 0.15);
}

.dialog-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  color: #90caf9;
  flex-shrink: 0;
}

.dialog-list {
  flex-shrink: 0;
  border: 1px solid #1e3a5a;
  border-radius: 3px;
}

.model-table {
  width: 100%;
}

/* 模型版本表列宽固定，禁止单元格换行；空间不足时由列宽保证完整显示 */
.model-table :deep(.el-table__cell .cell) {
  white-space: nowrap;
  word-break: keep-all;
  line-height: 24px;
}

.train-target {
  font-size: 11px;
  color: #90caf9;
}

.threshold-hint {
  color: #8a94a6;
  font-size: 11px;
  line-height: 1.6;
}

.model-pager {
  justify-content: center;
  padding: 6px 0;
}

.train-state {
  font-size: 11px;
  color: #90caf9;
  word-break: break-all;
}
</style>
