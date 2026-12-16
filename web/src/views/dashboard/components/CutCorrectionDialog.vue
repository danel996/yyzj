<template>
  <el-dialog v-model="visible" title="刀数校正" width="min(980px, 95vw)" append-to-body
    :close-on-click-modal="false" :close-on-press-escape="!applying" :show-close="!applying" @open="load">
    <p>上传包含 time（时间）、cumulative_cuts（累计刀数）两列的 xlsx。时间表示现场在该时刻已累计完成多少刀；累计刀数允许保持不变。</p>
    <el-alert type="info" :closable="false" show-icon>
      锚点之间按时间比例估算刀号，保留原采集时间与压力，推进距离随刀号调整。
      最后锚点之后的已有记录顺延校正偏移；缺失的逐刀记录保留为缺口。同号冲突时需修正锚点或处理误识别记录。
    </el-alert>
    <div class="actions">
      <el-button :disabled="busy" @click="download">下载刀数模板</el-button>
      <el-button type="primary" :disabled="busy" @click="fileInput?.click()">上传并预览</el-button>
      <input ref="fileInput" class="hidden" type="file" accept=".xlsx" @change="upload" />
      <span v-if="filename">{{ filename }}</span>
    </div>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <div v-loading="busy">
      <h4>{{ preview ? '待应用时间锚点' : '已保存时间锚点' }}</h4>
      <el-table :data="preview?.anchors ?? saved" size="small" border max-height="220" empty-text="尚未导入累计刀数记录">
        <el-table-column prop="time" label="时间" />
        <el-table-column prop="count" label="累计刀数" />
      </el-table>
      <template v-if="preview">
        <p>将修改 {{ preview.changed }} 条历史记录，后续从第 {{ preview.next_cut_no }} 刀开始。</p>
        <el-alert v-if="preview.errors.length" type="error" :closable="false" title="存在冲突，暂不可应用">
          <div v-for="item in preview.errors.slice(0, 10)" :key="item">{{ item }}</div>
        </el-alert>
        <el-table :data="preview.changes" size="small" border max-height="260" empty-text="无逐刀记录需要改号；将保存累计锚点并更新后续编号">
          <el-table-column prop="time" label="原采集时间（保留）" min-width="180" />
          <el-table-column prop="old_cut" label="原刀号" />
          <el-table-column prop="new_cut" label="校正刀号（估算）" min-width="140" />
          <el-table-column prop="distance_m" label="校正推进距离 / m" min-width="150" />
        </el-table>
        <p class="notice">本次锚点将替换此前导入的锚点。应用前请停止训练器；停止会中断所有工作面的训练任务。系统会自动备份；修改历史刀号后需重新全量训练预测与识别模型。</p>
        <el-button v-if="trainerRunning" :disabled="busy" @click="stopTrainer">停止训练器</el-button>
      </template>
      <el-alert v-if="success" type="success" :title="success" :closable="false" />
    </div>
    <template #footer>
      <el-button :disabled="applying" @click="visible = false">关闭</el-button>
      <el-button type="primary" :disabled="!preview?.can_apply || busy || trainerRunning" :loading="applying" @click="apply">应用校正</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import * as api from '@/api';
import type { CutCorrectionAnchor, CutCorrectionPreview } from '@/api/types';

const props = defineProps<{ modelValue: boolean; faceId: string }>();
const emit = defineEmits<{ (e: 'update:modelValue', value: boolean): void; (e: 'saved'): void }>();
const visible = computed({ get: () => props.modelValue, set: value => emit('update:modelValue', value) });
const preview = ref<CutCorrectionPreview | null>(null);
const saved = ref<CutCorrectionAnchor[]>([]);
const busy = ref(false);
const applying = ref(false);
const trainerRunning = ref(false);
const filename = ref('');
const error = ref('');
const success = ref('');
const fileInput = ref<HTMLInputElement | null>(null);
let generation = 0;
watch(() => props.faceId, () => {
  generation++; preview.value = null; saved.value = []; busy.value = false;
  if (visible.value) void load();
});

async function load() {
  const version = ++generation;
  preview.value = null; error.value = ''; success.value = ''; filename.value = ''; busy.value = true;
  try {
    const [result, trainer] = await Promise.all([api.fetchCutCorrection(props.faceId), api.fetchTrainer()]);
    if (generation === version) { saved.value = result.anchors; trainerRunning.value = trainer.running; }
  } catch (e) { if (generation === version) error.value = e instanceof Error ? e.message : '加载失败'; }
  finally { if (generation === version) busy.value = false; }
}
async function stopTrainer() {
  busy.value = true; error.value = '';
  try { await api.stopTrainer(); trainerRunning.value = false; }
  catch (e) { error.value = e instanceof Error ? e.message : '停止训练器失败'; }
  finally { busy.value = false; }
}
async function download() {
  try {
    const url = URL.createObjectURL(await api.fetchCutCorrectionTemplate(props.faceId));
    const link = document.createElement('a');
    link.href = url; link.download = `cut-correction-${props.faceId}.xlsx`; link.click();
    URL.revokeObjectURL(url);
  } catch (e) { error.value = e instanceof Error ? e.message : '下载失败'; }
}
async function upload(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0]; input.value = '';
  if (!file) return;
  preview.value = null; error.value = ''; success.value = ''; filename.value = file.name;
  if (!file.name.toLowerCase().endsWith('.xlsx')) { error.value = '请上传 .xlsx 文件'; return; }
  const version = ++generation;
  busy.value = true;
  try {
    const result = await api.previewCutCorrection(file, props.faceId);
    if (generation === version) preview.value = result;
  } catch (e) { if (generation === version) error.value = e instanceof Error ? e.message : '预览失败'; }
  finally { if (generation === version) busy.value = false; }
}
async function apply() {
  if (!preview.value?.can_apply || busy.value) return;
  const version = ++generation;
  busy.value = true; applying.value = true; error.value = '';
  try {
    const result = await api.applyCutCorrection(preview.value, props.faceId);
    if (version !== generation) return;
    saved.value = result.anchors; preview.value = null;
    success.value = `校正完成，修改 ${result.changed} 条记录，下一刀为 ${result.next_cut_no}。备份：${result.backup}${result.state_backup ? ` / ${result.state_backup}` : ''}`;
    emit('saved');
  } catch (e) {
    if (version === generation) {
      error.value = e instanceof Error ? e.message : '应用失败';
      preview.value = null;
    }
  } finally { if (version === generation) busy.value = false; applying.value = false; }
}
</script>

<style scoped>
.actions { display: flex; align-items: center; gap: 8px; margin: 16px 0; }
.hidden { display: none; }
.notice { color: #b88230; line-height: 1.7; }
p { line-height: 1.7; }
</style>
