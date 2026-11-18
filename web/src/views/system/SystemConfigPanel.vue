<template>
  <div class="config-panel">
    <div class="toolbar">
      <div class="toolbar-title">
        <h2>通用参数</h2>
      </div>
      <el-button size="small" :loading="loading" @click="load">重新加载</el-button>
    </div>

    <el-alert v-if="config?.restart_required" type="warning" :closable="false" show-icon class="config-alert">
      通用参数已修改，需重启 serve 生效。
    </el-alert>

    <div v-if="config" class="config-layout">
      <aside class="section-list">
        <button
          v-for="(item, name) in config.sections"
          :key="name"
          type="button"
          class="section-item"
          :class="{ active: section === name }"
          @click="section = name"
        >
          <span>{{ sectionLabel(name) }}</span>
          <small>r{{ item.revision }}</small>
        </button>
      </aside>
      <div class="config-editor">
        <div class="editor-head">
          <span class="mono">{{ section }}</span>
          <el-button size="small" type="primary" :loading="saving" @click="save">保存</el-button>
        </div>
        <el-input v-model="sectionText" type="textarea" :rows="16" class="mono editor" />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus';
import * as api from '@/api';
import type { SystemConfig } from '@/api/types';

const SECTION_LABELS: Record<string, string> = {
  app: '应用',
  paths: '路径',
  clean: '数据清洗',
  alerts: '预警阈值',
  algorithm: '算法开关',
  pb_hgb: 'PB_HGB',
  review: '审核规则',
  train: '训练策略',
  recognizer_train: '识别模型训练',
  server: '服务'
};

const loading = ref(false);
const saving = ref(false);
const config = ref<SystemConfig | null>(null);
const section = ref('');
const sectionText = ref('');

function sectionLabel(name: string) {
  return SECTION_LABELS[name] ? `${SECTION_LABELS[name]} · ${name}` : name;
}

async function load() {
  loading.value = true;
  try {
    config.value = await api.fetchSystemConfig();
    const keys = Object.keys(config.value.sections);
    if (!section.value || !config.value.sections[section.value]) {
      section.value = keys[0] || '';
    }
    syncText();
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '配置加载失败');
  } finally {
    loading.value = false;
  }
}

function syncText() {
  const current = config.value?.sections[section.value];
  sectionText.value = current ? JSON.stringify(current.data, null, 2) : '';
}

watch(section, syncText);

async function save() {
  if (!section.value) return;
  saving.value = true;
  try {
    const data = JSON.parse(sectionText.value) as Record<string, unknown>;
    const revision = config.value?.sections[section.value]?.revision;
    await api.updateSystemConfig(section.value, data, revision);
    await load();
    ElMessage.success('已保存；需重启 serve 生效');
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '保存失败');
  } finally {
    saving.value = false;
  }
}

onMounted(load);
defineExpose({ refresh: load });
</script>

<style scoped>
.toolbar { display: flex; justify-content: space-between; align-items: center; gap: 14px; margin: 4px 0 12px; }
.toolbar-title { display: flex; align-items: baseline; gap: 10px; min-width: 0; }
.toolbar-title h2 { margin: 0; font-size: 15px; color: #bbdefb; }
.config-alert { margin-bottom: 12px; }
.config-layout { display: grid; grid-template-columns: 220px minmax(0, 1fr); gap: 16px; min-height: 360px; }
.section-list { display: flex; flex-direction: column; gap: 6px; border-right: 1px solid rgba(79,195,247,.18); padding-right: 12px; }
.section-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  width: 100%;
  padding: 9px 10px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: #90caf9;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}
.section-item:hover { background: rgba(79,195,247,.08); }
.section-item.active { border-color: rgba(79,195,247,.5); background: rgba(79,195,247,.16); color: #e3f2fd; }
.section-item small { color: #6f9bbd; }
.config-editor { min-width: 0; display: flex; flex-direction: column; gap: 8px; }
.editor-head { display: flex; justify-content: space-between; align-items: center; }
.editor :deep(textarea) { font-family: var(--screen-mono); font-size: 12px; line-height: 1.55; }
.mono { font-family: var(--screen-mono); }
@media (max-width: 760px) {
  .toolbar { flex-direction: column; align-items: flex-start; }
  .config-layout { grid-template-columns: 1fr; }
  .section-list { flex-direction: row; flex-wrap: wrap; border-right: none; padding-right: 0; }
}
</style>
