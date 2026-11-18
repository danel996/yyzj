<template>
  <el-dialog
    v-model="visible"
    title="导入历史数据"
    width="min(640px, 94vw)"
    top="6vh"
    class="step-dialog"
    append-to-body
    :close-on-click-modal="false"
  >
    <div v-loading="loading" class="history-body">
      <div class="face-line">
        <span class="face-name">{{ detail?.profile.name || detail?.profile.id || faceId }}</span>
        <span class="muted">支架 {{ detail?.profile.n_supports ?? '-' }} 台 · 每刀 {{ detail?.profile.step_m ?? '-' }} m</span>
      </div>

      <div class="upload-row">
        <el-upload :show-file-list="false" :http-request="handleUpload" accept=".xlsx" :disabled="uploading">
          <el-button size="small" type="primary" :loading="uploading">选择 xlsx</el-button>
        </el-upload>
        <span v-if="!detail?.profile.support_spacing_m" class="spacing-input">
          支架间距
          <el-input-number v-model="spacingInput" :min="0.001" :step="0.05" :precision="3" size="small" />
          m
        </span>
      </div>

      <el-alert type="info" :closable="false" show-icon class="warn-item">
        历史数据会直接写入本地库，之后训练只读库；xlsx 不再保留副本。
        每个工作面只允许导入一次，导入后不可覆盖——改历史请删除工作面后重建。
      </el-alert>

      <div v-if="xlsx" class="xlsx-summary">
        <div class="summary-title">{{ xlsx.file }}</div>
        <div class="summary-grid">
          <span>Sheet</span><b>{{ xlsx.sheet }}（表头第 {{ xlsx.header_row }} 行）</b>
          <span>格式</span><b>{{ xlsx.format === 'long' ? '长表' : '宽表' }}</b>
          <span>支架</span><b>{{ xlsx.n_supports }} 台</b>
          <span>刀数</span><b>{{ xlsx.cuts }} 刀</b>
          <span>支架间距</span><b>{{ xlsx.support_spacing_m ? `${xlsx.support_spacing_m} m` : '无法推断，请手工填写' }}</b>
          <span>每刀推进</span><b>{{ xlsx.step_m ?? '—' }} m</b>
          <span>工作面长度</span><b>{{ xlsx.face_length_m ? `${xlsx.face_length_m} m` : '—' }}</b>
          <span>最后一刀</span><b>{{ xlsx.last_cut }} · {{ xlsx.last_distance_m.toFixed(2) }} m</b>
          <span>建议起始刀号</span><b>{{ xlsx.suggested.start_cut }}</b>
          <span>建议起始距离</span><b>{{ xlsx.suggested.base_distance_m.toFixed(2) }} m</b>
          <span>建议每刀推进</span><b>{{ xlsx.suggested.step_m ?? '—' }} m</b>
        </div>
      </div>

      <el-alert v-if="supportsMismatch" type="error" :closable="false" show-icon>
        历史表支架数 {{ xlsx?.n_supports }} 与工作面支架数 {{ detail?.profile.n_supports }} 不一致。
        支架数创建后不可修改，请删除该工作面后按历史表重新创建。
      </el-alert>
      <el-alert v-for="item in blockingIssues" :key="`${item.code}-${item.field}`" type="error" :closable="false" show-icon class="warn-item">
        {{ item.message }}
      </el-alert>
      <el-alert v-if="!supportsMismatch && stepBlocking" type="error" :closable="false" show-icon>
        历史表建议每刀推进 {{ xlsx?.suggested.step_m }} m，与工作面当前 {{ detail?.profile.step_m }} m 相差超过 5%，
        请先修正历史表或创建参数。
      </el-alert>
      <el-alert v-if="!supportsMismatch && !stepBlocking && stepMismatch" type="warning" :closable="false" show-icon>
        历史表建议每刀推进 {{ xlsx?.suggested.step_m }} m，与工作面当前 {{ detail?.profile.step_m }} m 不一致。
        本次不会修改工作面参数；可以继续导入，但请确认推进距离是否匹配。
      </el-alert>
      <el-alert v-for="item in xlsx?.warnings || []" :key="item" type="warning" :closable="false" show-icon class="warn-item">
        {{ item }}
      </el-alert>
    </div>

    <template #footer>
      <el-button size="small" @click="visible = false">取消</el-button>
      <el-button size="small" type="primary" :loading="saving" :disabled="!xlsx || !pendingFile || supportsMismatch || blockingIssues.length > 0 || stepBlocking" @click="save">
        导入并入库
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus';
import * as api from '@/api';
import type { FaceDetail, XlsxSummary } from '@/api/types';

const emit = defineEmits<{
  (event: 'saved', id: string): void;
  (event: 'ready', id: string): void;
}>();

const visible = ref(false);
const loading = ref(false);
const uploading = ref(false);
const saving = ref(false);
const faceId = ref('');
const detail = ref<FaceDetail | null>(null);
const xlsx = ref<XlsxSummary | null>(null);
const pendingFile = ref<File | null>(null);
const spacingInput = ref<number | null>(null);

const supportsMismatch = computed(
  () => Boolean(xlsx.value && detail.value && xlsx.value.n_supports !== detail.value.profile.n_supports)
);
const blockingIssues = computed(() =>
  (xlsx.value?.issues || []).filter(
    (item) => item.level === 'error' && !(item.code === 'spacing_missing' && spacingInput.value)
  )
);
const stepBlocking = computed(() => {
  if (!xlsx.value || !detail.value) return false;
  const suggested = xlsx.value.suggested.step_m;
  if (suggested === null || suggested === undefined) return false;
  const current = Number(detail.value.profile.step_m);
  return Math.abs(Number(suggested) - current) > Math.max(0.05, current * 0.05);
});
const stepMismatch = computed(() => {
  if (!xlsx.value || !detail.value) return false;
  const suggested = xlsx.value.suggested.step_m;
  if (suggested === null || suggested === undefined) return false;
  return Math.abs(Number(suggested) - Number(detail.value.profile.step_m)) > 1e-6;
});

async function open(id: string) {
  visible.value = true;
  faceId.value = id;
  loading.value = true;
  detail.value = null;
  xlsx.value = null;
  pendingFile.value = null;
  try {
    detail.value = await api.fetchFace(id);
    spacingInput.value = detail.value.profile.support_spacing_m ?? null;
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '工作面加载失败');
    visible.value = false;
  } finally {
    loading.value = false;
  }
}

async function handleUpload(options: { file: File }) {
  uploading.value = true;
  try {
    pendingFile.value = options.file;
    xlsx.value = await api.validateFaceXlsx(options.file, faceId.value);
    ElMessage.success('xlsx 解析完成');
  } catch (error) {
    pendingFile.value = null;
    xlsx.value = null;
    ElMessage.error(error instanceof Error ? error.message : '上传失败');
  } finally {
    uploading.value = false;
  }
}

async function save() {
  if (!detail.value || !xlsx.value || !pendingFile.value) return;
  if (supportsMismatch.value) {
    ElMessage.error('支架数不一致，无法导入');
    return;
  }
  saving.value = true;
  try {
    // 先落工作面参数（几何/起始刀号），再把历史写进库：导入时要用新几何做校验。
    const payload = {
      ...detail.value.profile,
      revision: detail.value.revision,
      support_spacing_m: spacingInput.value ?? xlsx.value.support_spacing_m ?? detail.value.profile.support_spacing_m,
      face_length_m: xlsx.value.face_length_m ?? detail.value.profile.face_length_m,
      recognizer: {
        ...detail.value.profile.recognizer,
        start_cut: xlsx.value.suggested.start_cut,
        base_distance_m: xlsx.value.suggested.base_distance_m
      }
    };
    const saved = await api.updateFace(faceId.value, payload);
    emit('saved', faceId.value);
    if (saved.restart_required?.length) {
      ElMessage.warning('工作面参数已保存；请先重启 serve，再重新导入历史数据');
      visible.value = false;
      return;
    }
    const result = await api.importFaceXlsx(faceId.value, pendingFile.value);
    visible.value = false;
    ElMessage.success(`历史数据已入库 ${result.imported ?? xlsx.value.cuts} 刀`);
    emit('ready', faceId.value);
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '导入失败');
  } finally {
    saving.value = false;
  }
}

defineExpose({ open });
</script>

<style scoped>
.history-body {
  max-height: 66vh;
  overflow-y: auto;
  padding-right: 4px;
}

.face-line {
  display: flex;
  align-items: baseline;
  gap: 12px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--screen-border-soft);
}

.face-name {
  color: #fff;
  font-size: 15px;
  font-weight: 600;
}

.muted {
  color: var(--screen-dim);
  font-size: 11px;
}

.upload-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 14px 0;
}

.spacing-input {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: #7fa7c9;
  font-size: 11px;
}

.xlsx-summary {
  padding: 10px 12px;
  margin-bottom: 12px;
  border: 1px solid rgba(79, 195, 247, 0.22);
  border-radius: 8px;
  background: rgba(12, 40, 72, 0.5);
  color: #cfe8ff;
  font-size: 12px;
}

.summary-title {
  margin-bottom: 8px;
  color: #fff;
  font-family: var(--screen-mono);
  word-break: break-all;
}

.summary-grid {
  display: grid;
  grid-template-columns: 110px 1fr;
  gap: 5px 10px;
}

.summary-grid span {
  color: #7fa7c9;
}

.summary-grid b {
  font-weight: 400;
  color: #e3f2fd;
}

.warn-item {
  margin-top: 6px;
}
</style>

<style>
.step-dialog.el-dialog {
  display: flex;
  flex-direction: column;
  max-height: 90vh;
  background: linear-gradient(180deg, #0a1f3d 0%, #070f1a 100%);
  border: 1px solid var(--screen-border);
  border-radius: 10px;
}

.step-dialog .el-dialog__header {
  border-bottom: 1px solid var(--screen-border-soft);
}

.step-dialog .el-dialog__title {
  color: var(--screen-accent);
  font-size: 15px;
}

.step-dialog .el-dialog__body {
  padding: 14px 18px;
  min-height: 0;
}

.step-dialog .el-dialog__footer {
  border-top: 1px solid var(--screen-border-soft);
  padding: 10px 18px;
}
</style>
