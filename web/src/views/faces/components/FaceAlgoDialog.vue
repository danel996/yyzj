<template>
  <el-dialog
    v-model="visible"
    title="算法参数"
    width="min(760px, 94vw)"
    top="7vh"
    class="step-dialog"
    append-to-body
    :close-on-click-modal="false"
  >
    <div v-loading="loading" class="algo-body">
      <div class="face-line">
        <span class="face-name">{{ faceId }}</span>
        <span class="muted">按面覆盖；未填写的项沿用全局设置</span>
      </div>

      <el-alert type="info" :closable="false" show-icon class="algo-hint">
        这些参数只影响当前工作面。修改后需要重新训练对应算法；部分参数需重启 serve 后生效。
      </el-alert>

      <div class="algo-layout">
        <aside class="section-list">
          <button
            v-for="name in sections"
            :key="name"
            type="button"
            class="section-item"
            :class="{ active: section === name }"
            @click="selectSection(name)"
          >
            <span>{{ sectionLabel(name) }}</span>
            <small>{{ hasOverride(name) ? '已覆盖' : '全局' }}</small>
          </button>
        </aside>
        <div class="editor">
          <div class="editor-head">
            <span class="mono">{{ section }}</span>
            <div class="editor-actions">
              <el-button size="small" text @click="resetSection">恢复全局</el-button>
              <el-button size="small" type="primary" :loading="saving" @click="save">保存</el-button>
            </div>
          </div>
          <el-input v-model="sectionText" type="textarea" :rows="16" class="mono" />
          <div class="editor-foot">
            <span v-if="section === 'pinn'">PINN 默认 members=1、epochs=50；CPU 上可先降低这两个值。</span>
            <span v-else-if="section === 'lightgbm'">roll_windows 使用数组，例如 [5, 10, 20, 50]。</span>
            <span v-else>保存的是该段的覆盖值；空对象表示沿用全局。</span>
          </div>
        </div>
      </div>
    </div>

    <template #footer>
      <el-button size="small" @click="visible = false">关闭</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus';
import * as api from '@/api';
import type { FaceConfigResponse, FaceConfigSection } from '@/api/types';

const SECTIONS = ['train', 'lightgbm', 'pinn', 'pb_hgb', 'clean'] as const;
const LABELS: Record<string, string> = {
  train: '通用训练',
  lightgbm: 'LightGBM',
  pinn: 'PINN',
  pb_hgb: 'PB_HGB',
  clean: '数据清洗'
};

const visible = ref(false);
const loading = ref(false);
const saving = ref(false);
const faceId = ref('');
const section = ref<string>('train');
const data = ref<FaceConfigResponse | null>(null);
const sectionText = ref('');

const sections = SECTIONS;

function sectionLabel(name: string) {
  return LABELS[name] || name;
}

function hasOverride(name: string) {
  return Boolean(data.value?.sections?.[name]);
}

function currentData(name: string) {
  const override: FaceConfigSection | undefined = data.value?.sections?.[name];
  return override?.data ?? data.value?.effective?.[name] ?? {};
}

function selectSection(name: string) {
  section.value = name;
  sectionText.value = JSON.stringify(currentData(name), null, 2);
}

async function open(id: string) {
  visible.value = true;
  faceId.value = id;
  loading.value = true;
  data.value = null;
  try {
    data.value = await api.fetchFaceConfig(id);
    selectSection(section.value);
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '算法参数加载失败');
    visible.value = false;
  } finally {
    loading.value = false;
  }
}

function resetSection() {
  sectionText.value = '{}';
}

async function save() {
  if (!faceId.value) return;
  saving.value = true;
  try {
    const parsed = JSON.parse(sectionText.value) as Record<string, unknown>;
    const revision = data.value?.sections?.[section.value]?.revision;
    await api.updateFaceConfig(faceId.value, section.value, parsed, revision);
    data.value = await api.fetchFaceConfig(faceId.value);
    ElMessage.success('已保存；请重新训练对应算法');
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '保存失败，请检查 JSON 格式');
  } finally {
    saving.value = false;
  }
}

defineExpose({ open });
</script>

<style scoped>
.algo-body {
  max-height: 68vh;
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

.algo-hint {
  margin: 12px 0;
}

.algo-layout {
  display: grid;
  grid-template-columns: 150px minmax(0, 1fr);
  gap: 14px;
}

.section-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  border-right: 1px solid rgba(79, 195, 247, 0.18);
  padding-right: 12px;
}

.section-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  width: 100%;
  padding: 8px 10px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: #8fb0c8;
  font-family: inherit;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}

.section-item small {
  color: #5f88ab;
  font-size: 9px;
}

.section-item.active {
  border-color: rgba(79, 195, 247, 0.45);
  background: rgba(79, 195, 247, 0.12);
  color: #fff;
}

.editor {
  min-width: 0;
}

.editor-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
}

.editor-head .mono {
  color: #90caf9;
  font-size: 12px;
}

.editor-actions {
  display: flex;
  gap: 6px;
}

.editor-foot {
  margin-top: 6px;
  color: #5f88ab;
  font-size: 10px;
  line-height: 1.5;
}
</style>
