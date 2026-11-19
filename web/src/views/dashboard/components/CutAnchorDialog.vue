<template>
  <el-dialog
    v-model="visible"
    title="刀号标定"
    width="1200px"
    destroy-on-close
    @open="load"
  >
    <CutHeatmap v-if="faceId" :face-id="faceId" class="heatmap" />
    <div v-if="loading" class="empty">正在读取刀号…</div>
    <div v-else-if="error" class="empty err">{{ error }}</div>
    <div v-else-if="info" class="body">
      <div class="summary">
        系统已处理到第 <b>{{ info.current_cut }}</b> 刀，预测第 <b>{{ info.next_cut_no }}</b> 刀
      </div>

      <el-form label-width="112px" class="form" @submit.prevent="save">
        <el-form-item label="现场已推进到">
          <el-input-number
            v-model="anchorCut"
            :min="info.min_anchor_cut"
            :step="1"
            step-strictly
            style="width: 180px"
          />
          <span class="unit">刀</span>
          <div class="rule">
            按现场实际推进情况填写；刀号必须大于已有数据的最新一刀（第 {{ info.max_cut }} 刀）。
            预填值不代表系统建议，请核对现场实际推进到第几刀。
          </div>
        </el-form-item>
      </el-form>

      <div class="preview">
        保存后：系统已处理到第 <b>{{ anchorCut }}</b> 刀，下一刀预测第 <b>{{ anchorCut + 1 }}</b> 刀
      </div>
    </div>

    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="saving" :disabled="!valid" @click="save">保存</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent, ref } from 'vue';
import { ElMessage } from 'element-plus';
import * as api from '@/api';
import type { CutAnchorInfo } from '@/api/types';
// 热力图按需加载：首页卡片也会打开本对话框，不让首页一进来就拉 ECharts
const CutHeatmap = defineAsyncComponent(() => import('./CutHeatmap.vue'));

/**
 * 刀号标定：只输入“现场已推进到”N（现场实际推进到的刀号）。
 * N 必须大于系统里已有的末刀 M；保存后系统已处理到第 N 刀、预测第 N+1 刀，历史刀号不动，
 * M+1…N 记为缺口。新刀到来前可以再次标定纠正手误。
 * 上方的压力热力图只作参考：操作人员据此数往返轨迹、核对刀号，点击不会自动填值。
 */
const props = defineProps<{ modelValue: boolean; faceId: string }>();
const emit = defineEmits<{
  (event: 'update:modelValue', value: boolean): void;
  (event: 'saved'): void;
}>();

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value)
});

const info = ref<CutAnchorInfo | null>(null);
const loading = ref(false);
const saving = ref(false);
const error = ref('');
const anchorCut = ref(1);

const valid = computed(() =>
  Boolean(info.value) && Number.isInteger(anchorCut.value)
  && anchorCut.value >= (info.value?.min_anchor_cut ?? 1)
);

async function load() {
  loading.value = true;
  error.value = '';
  try {
    info.value = await api.fetchCutAnchor(props.faceId);
    // 标定过且当前刀已领先库内末刀时默认填当前刀，否则填最小合法值（末刀 + 1）
    anchorCut.value = Math.max(info.value.current_cut, info.value.min_anchor_cut);
  } catch (err) {
    error.value = err instanceof Error ? err.message : '读取刀号失败';
  } finally {
    loading.value = false;
  }
}

async function save() {
  if (!valid.value || saving.value) return;
  saving.value = true;
  try {
    const result = await api.setCutAnchor(props.faceId, { anchor_cut: anchorCut.value });
    ElMessage.success(`已标定：系统已处理到第 ${result.anchor_cut} 刀，下一刀预测第 ${result.next_cut_no} 刀`);
    emit('saved');
    visible.value = false;
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '保存标定失败');
  } finally {
    saving.value = false;
  }
}
</script>

<style scoped>
.heatmap {
  margin-bottom: 14px;
}

.body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.empty {
  padding: 28px 0;
  text-align: center;
  color: #8a94a6;
}

.empty.err {
  color: #f56c6c;
}

.summary {
  font-size: 13px;
  color: #cfd8e6;
}

.form :deep(.el-form-item) {
  margin-bottom: 0;
}

.rule {
  width: 100%;
  margin-top: 4px;
  color: #9aa7ba;
  font-size: 12px;
  line-height: 1.4;
}

.unit {
  margin-left: 8px;
  color: #cfd8e6;
  font-size: 13px;
}

.preview {
  padding: 8px 10px;
  border-left: 3px solid #409eff;
  background: rgba(64, 158, 255, 0.08);
  color: #cfd8e6;
  font-size: 12px;
  line-height: 1.7;
}
</style>
