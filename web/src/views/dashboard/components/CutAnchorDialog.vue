<template>
  <el-dialog
    v-model="visible"
    title="刀号标定"
    width="620px"
    destroy-on-close
    @open="load"
  >
    <div v-if="loading" class="empty">正在读取编号状态…</div>
    <div v-else-if="error" class="empty err">{{ error }}</div>
    <div v-else-if="info" class="body">
      <div class="summary">
        <span>库内末刀 <b>第 {{ info.last_cut?.cut_no ?? 0 }} 刀</b></span>
        <span v-if="info.last_cut?.cut_time"> · {{ info.last_cut.cut_time }}</span>
        <span> · 预测第 <b>{{ info.next_cut_no }}</b> 刀</span>
        <span class="badge" :class="info.numbering.numbering === 'inferred' ? 'inferred' : 'confirmed'">
          {{ info.numbering.numbering === 'inferred' ? '推断' : '已确认' }}
        </span>
      </div>

      <div class="hint">
        距上一刀
        <b>{{ fmt(info.estimate.hours) }} 小时</b>
        （非检修 {{ fmt(info.estimate.production_hours) }} 小时），按历史节奏估计漏
        <b>{{ info.estimate.missed_min }}–{{ info.estimate.missed_max }} 刀</b>；
        建议值 <b>{{ info.suggested_cut }}</b>（仅提示，不自动采用）。
      </div>

      <el-form label-width="118px" class="form">
        <el-form-item label="当前刀号">
          <el-input-number v-model="form.anchor_cut" :min="1" style="width: 180px" />
          <span class="unit">刀</span>
          <span class="sub">保存后：实测第 {{ form.anchor_cut }} 刀，预测第 {{ form.anchor_cut + 1 }} 刀</span>
        </el-form-item>
        <el-form-item label="操作人">
          <el-input v-model="form.operator" placeholder="可留空" />
        </el-form-item>
        <el-form-item label="依据 / 备注">
          <el-input v-model="form.note" placeholder="例如：班报记录、现场确认无漏刀" />
        </el-form-item>
        <el-form-item label="生效方式">
          <el-radio-group v-model="form.mode">
            <el-radio value="forward">只影响下一刀</el-radio>
            <el-radio value="retro" :disabled="frozen">
              回溯重编号（仅 burn-in）
            </el-radio>
          </el-radio-group>
        </el-form-item>
      </el-form>

      <div class="preview">
        <template v-if="form.mode === 'retro'">
          将把第 {{ info.numbering.confirmed_until_cut + 1 }} 刀之后的 {{ retroCount }} 刀整体平移
          <b>{{ form.anchor_cut - (info.last_cut?.cut_no ?? 0) >= 0 ? '+' : '' }}{{ form.anchor_cut - (info.last_cut?.cut_no ?? 0) }}</b>，
          并重写识别内核状态。
        </template>
        <template v-else>
          保存后：当前刀第 <b>{{ form.anchor_cut }}</b> 刀，预测第 <b>{{ form.anchor_cut + 1 }}</b> 刀；
          历史刀号不动，跳过的 {{ Math.max(0, form.anchor_cut - (info.last_cut?.cut_no ?? 0)) }} 刀记入缺口。
        </template>
      </div>

      <div v-if="info.anchors.length" class="anchors">
        <div class="anchors-title">最近标定</div>
        <div v-for="a in info.anchors.slice(0, 5)" :key="a.id" class="anchor-row">
          <span class="mono">{{ a.created_at }}</span>
          <span>{{ modeText(a.mode) }} → 第 {{ a.anchor_cut }} 刀</span>
          <span class="muted">{{ a.operator || '未署名' }} {{ a.note || '' }}</span>
        </div>
      </div>

      <el-collapse v-if="decisions.length || minutes.length" class="evidence">
        <el-collapse-item title="最近判断证据（活动概率 / 分钟压力）" name="evidence">
          <div v-if="decisions.length" class="evidence-block">
            <div class="evidence-title">每 5 分钟活动概率（最近 12 条）</div>
            <div class="rows">
              <div v-for="(d, i) in recentDecisions" :key="`d-${i}`" class="row">
                <span class="mono">{{ d.判断时间 }}</span>
                <span :class="scoreClass(d.活动概率)">{{ fmtScore(d.活动概率) }}</span>
                <span class="muted">{{ d.状态 }}</span>
              </div>
            </div>
          </div>
          <div v-if="minutes.length" class="evidence-block">
            <div class="evidence-title">原始分钟压力（最近 12 分钟）</div>
            <div class="rows">
              <div v-for="m in recentMinutes" :key="m.minute" class="row">
                <span class="mono">{{ m.minute }}</span>
                <span>左前 {{ pressureText(m.left) }}</span>
                <span class="muted">右前 {{ pressureText(m.right) }}</span>
              </div>
            </div>
          </div>
        </el-collapse-item>
      </el-collapse>
    </div>

    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button :loading="confirming" :disabled="!info || !info.last_cut" @click="confirm">
        确认编号无误
      </el-button>
      <el-button type="primary" :loading="saving" :disabled="!info" @click="save">
        保存标定
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue';
import { ElMessage } from 'element-plus';
import * as api from '@/api';
import type { CutAnchorInfo, OpcMinuteRow } from '@/api/types';

const props = defineProps<{ modelValue: boolean; faceId: string }>();
const emit = defineEmits<{
  (event: 'update:modelValue', value: boolean): void;
  (event: 'saved'): void;
}>();

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value)
});

type DecisionRow = { 判断时间?: string; 活动概率?: number | null; 状态?: string };

const info = ref<CutAnchorInfo | null>(null);
const loading = ref(false);
const saving = ref(false);
const confirming = ref(false);
const error = ref('');
const decisions = ref<DecisionRow[]>([]);
const minutes = ref<OpcMinuteRow[]>([]);
const form = ref({
  anchor_cut: 1,
  operator: '',
  note: '',
  mode: 'forward' as 'forward' | 'retro'
});

const frozen = computed(() => Boolean(info.value?.numbering.numbering_confirmed));
const retroCount = computed(() => {
  const last = info.value?.last_cut?.cut_no ?? 0;
  const from = (info.value?.numbering.confirmed_until_cut ?? 0) + 1;
  return Math.max(0, last - from + 1);
});

const recentDecisions = computed(() => decisions.value.slice(-12).reverse());
const recentMinutes = computed(() => minutes.value.slice(-12).reverse());

function fmtScore(value: unknown): string {
  return typeof value === 'number' ? value.toFixed(3) : '-';
}

function scoreClass(value: unknown): string {
  return typeof value === 'number' && value >= 0.5 ? 'hot' : '';
}

function pressureText(values?: Array<number | null> | null): string {
  if (!values?.length) return '-';
  const valid = values.filter((x): x is number => typeof x === 'number');
  if (!valid.length) return '-';
  const max = Math.max(...valid);
  const avg = valid.reduce((sum, x) => sum + x, 0) / valid.length;
  return `max ${max.toFixed(1)} / avg ${avg.toFixed(1)}`;
}

function fmt(value: number | null | undefined): string {
  if (value === null || value === undefined) return '-';
  return Number(value).toFixed(1);
}

function modeText(mode: string): string {
  if (mode === 'retro') return '回溯';
  if (mode === 'confirm') return '确认';
  return '向前';
}

async function load() {
  loading.value = true;
  error.value = '';
  try {
    info.value = await api.fetchCutAnchor(props.faceId);
    form.value.anchor_cut = info.value.suggested_cut || info.value.next_cut_no || 1;
    form.value.operator = localStorage.getItem('yyzj.operator') || '';
    form.value.note = '';
    form.value.mode = frozen.value ? 'forward' : 'forward';
    void loadEvidence();
  } catch (err) {
    error.value = err instanceof Error ? err.message : '读取标定信息失败';
  } finally {
    loading.value = false;
  }
}

async function loadEvidence() {
  const [decisionsRes, minutesRes] = await Promise.allSettled([
    api.fetchOpcDecisions(200),
    api.fetchOpcMinutes(undefined, undefined, 60)
  ]);
  decisions.value = decisionsRes.status === 'fulfilled'
    ? (decisionsRes.value.items as DecisionRow[])
    : [];
  minutes.value = minutesRes.status === 'fulfilled' ? minutesRes.value.items : [];
}

async function save() {
  saving.value = true;
  try {
    const result = await api.setCutAnchor(props.faceId, {
      anchor_cut: form.value.anchor_cut,
      operator: form.value.operator.trim() || null,
      note: form.value.note.trim() || null,
      mode: form.value.mode
    });
    if (form.value.operator.trim()) {
      localStorage.setItem('yyzj.operator', form.value.operator.trim());
    }
    ElMessage.success(`标定已保存：实测第 ${result.anchor_cut} 刀，预测第 ${result.next_cut_no} 刀`);
    emit('saved');
    visible.value = false;
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '保存标定失败');
  } finally {
    saving.value = false;
  }
}

async function confirm() {
  confirming.value = true;
  try {
    const result = await api.confirmNumbering(props.faceId, form.value.note.trim() || undefined);
    ElMessage.success(`编号已确认到第 ${result.confirmed_until_cut} 刀`);
    emit('saved');
    visible.value = false;
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '确认编号失败');
  } finally {
    confirming.value = false;
  }
}
</script>

<style scoped>
.body {
  display: flex;
  flex-direction: column;
  gap: 10px;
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

.badge {
  margin-left: 8px;
  padding: 1px 7px;
  border-radius: 8px;
  font-size: 11px;
}

.badge.inferred {
  background: rgba(230, 162, 60, 0.18);
  color: #e6a23c;
  border: 1px solid rgba(230, 162, 60, 0.5);
}

.badge.confirmed {
  background: rgba(103, 194, 58, 0.16);
  color: #67c23a;
  border: 1px solid rgba(103, 194, 58, 0.5);
}

.hint {
  padding: 8px 10px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.04);
  color: #9aa7ba;
  font-size: 12px;
  line-height: 1.7;
}

.form :deep(.el-form-item) {
  margin-bottom: 12px;
}

.unit {
  margin-left: 6px;
  color: #9aa7ba;
}

.sub {
  margin-left: 12px;
  color: #9aa7ba;
  font-size: 12px;
}

.preview {
  padding: 8px 10px;
  border-left: 3px solid #409eff;
  background: rgba(64, 158, 255, 0.08);
  color: #cfd8e6;
  font-size: 12px;
  line-height: 1.7;
}

.anchors {
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  padding-top: 8px;
}

.anchors-title {
  font-size: 12px;
  color: #8a94a6;
  margin-bottom: 6px;
}

.anchor-row {
  display: flex;
  gap: 10px;
  font-size: 12px;
  line-height: 1.8;
  color: #cfd8e6;
}

.anchor-row .muted {
  color: #8a94a6;
}

.mono {
  font-variant-numeric: tabular-nums;
}

.evidence {
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  padding-top: 4px;
}

.evidence-block + .evidence-block {
  margin-top: 8px;
}

.evidence-title {
  font-size: 12px;
  color: #8a94a6;
  margin-bottom: 4px;
}

.rows {
  max-height: 150px;
  overflow-y: auto;
}

.row {
  display: flex;
  gap: 10px;
  font-size: 11px;
  line-height: 1.7;
  color: #cfd8e6;
  white-space: nowrap;
}

.row .muted {
  color: #8a94a6;
  overflow: hidden;
  text-overflow: ellipsis;
}

.row .hot {
  color: #e6a23c;
  font-weight: 600;
}
</style>
