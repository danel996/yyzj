<template>
  <el-dialog
    v-model="visible"
    title="新建工作面"
    width="480px"
    :close-on-click-modal="false"
    :before-close="beforeClose"
  >
    <el-form label-width="120px" size="small">
      <el-form-item label="数据源">
        <el-radio-group v-model="form.source_kind" @change="onSourceKind">
          <el-radio value="opcua">现场 OPC</el-radio>
          <el-radio value="demo">40109 演示（mock 回放）</el-radio>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="工作面名称">
        <el-input v-model="form.name" placeholder="例如 40180 工作面" />
      </el-form-item>
      <el-form-item v-if="isDemo" label="演示出刀间隔 (秒)">
        <el-input-number
          v-model="form.demo_cut_seconds"
          :min="DEMO_CUT_SECONDS_MIN"
          :max="DEMO_CUT_SECONDS_MAX"
          :step="5"
        />
        <div class="hint">
          mock 每 {{ form.demo_cut_seconds }} 秒出一刀；采集周期自动取 {{ demoRefresh }} 秒。
          业务时间按历史刀间隔推进，算法看到的刀间隔与真实工况一致。运行中不提供调速。
        </div>
      </el-form-item>
      <el-form-item label="支架数量" required>
        <el-input-number v-model="form.n_supports" :min="1" />
      </el-form-item>
      <el-form-item label="每刀推进 (m)">
        <el-input-number v-model="form.step_m" :min="0.001" :step="0.001" :precision="3" />
      </el-form-item>
      <el-form-item label="支架间距 (m)">
        <el-input-number v-model="form.support_spacing_m" :min="0.001" :step="0.05" :precision="3" />
      </el-form-item>
      <el-form-item label="启用算法" required>
        <el-checkbox-group v-model="form.algorithms" class="algo-group">
          <el-checkbox v-for="alg in ALGORITHM_OPTIONS" :key="alg" :value="alg">
            {{ algorithmShort(alg) }}
          </el-checkbox>
        </el-checkbox-group>
      </el-form-item>
      <el-form-item label="检修时间">
        <div class="maint-row">
          <el-switch v-model="form.maintenance_enabled" />
          <template v-if="form.maintenance_enabled">
            <el-input-number
              v-model="form.maintenance_start_hour"
              :min="0"
              :max="23"
              controls-position="right"
              class="hour-input"
            />
            <span class="maint-sep">–</span>
            <el-input-number
              v-model="form.maintenance_end_hour"
              :min="0"
              :max="23"
              controls-position="right"
              class="hour-input"
            />
            <span class="maint-unit">时</span>
          </template>
          <span v-else class="maint-off">不启用</span>
        </div>
      </el-form-item>
    </el-form>

    <el-alert v-if="errors.length" type="error" :closable="false" show-icon>
      <div v-for="item in errors" :key="item">{{ item }}</div>
    </el-alert>

    <template #footer>
      <el-button size="small" @click="close">取消</el-button>
      <el-button size="small" type="primary" :loading="creating" @click="create">创建</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus';
import * as api from '@/api';
import type { FacePayload } from '@/api/types';
import { algorithmShort } from '@/constants/screen';
import {
  ALGORITHM_OPTIONS,
  DEFAULT_ALGORITHMS,
  DEFAULT_MAINTENANCE_END,
  DEFAULT_MAINTENANCE_START,
  DEFAULT_RECOGNIZER_ID,
  DEMO_CUT_SECONDS_DEFAULT,
  DEMO_CUT_SECONDS_MAX,
  DEMO_CUT_SECONDS_MIN,
  blankFacePayload,
  demoRefreshSeconds,
  facePreset,
  guessRecognizerId
} from './faceDefaults';

const emit = defineEmits<{ (event: 'created', id: string): void }>();
const visible = ref(false);
const creating = ref(false);
const errors = ref<string[]>([]);
const form = reactive({
  source_kind: 'opcua' as 'opcua' | 'demo',
  demo_cut_seconds: DEMO_CUT_SECONDS_DEFAULT,
  name: '',
  n_supports: 172,
  step_m: 0.865,
  support_spacing_m: 1.75,
  algorithms: [...DEFAULT_ALGORITHMS],
  maintenance_enabled: true,
  maintenance_start_hour: DEFAULT_MAINTENANCE_START,
  maintenance_end_hour: DEFAULT_MAINTENANCE_END
});

const isDemo = computed(() => form.source_kind === 'demo');
const demoRefresh = computed(() => demoRefreshSeconds(Number(form.demo_cut_seconds) || DEMO_CUT_SECONDS_DEFAULT));

/** 选“40109 演示”时套用演示预设的几何参数，并关闭检修窗口（mock 连续回放）。 */
function onSourceKind() {
  if (!isDemo.value) return;
  const preset = facePreset('40109');
  form.n_supports = preset.n_supports;
  form.step_m = preset.step_m;
  form.support_spacing_m = preset.support_spacing_m;
  form.demo_cut_seconds = preset.demo_cut_seconds;
  form.maintenance_enabled = false;
  if (!form.name.trim()) form.name = '40109 演示';
}

function reset() {
  form.source_kind = 'opcua';
  form.demo_cut_seconds = DEMO_CUT_SECONDS_DEFAULT;
  form.name = '';
  form.n_supports = 172;
  form.step_m = 0.865;
  form.support_spacing_m = 1.75;
  form.algorithms = [...DEFAULT_ALGORITHMS];
  form.maintenance_enabled = true;
  form.maintenance_start_hour = DEFAULT_MAINTENANCE_START;
  form.maintenance_end_hour = DEFAULT_MAINTENANCE_END;
  errors.value = [];
}

/**
 * 识别器不在新建时选择（在“配置 OPC”里设置/更换）：这里只按工作面名称给个初值，
 * 名称里含某个识别器的工作面号就用它，猜不到用默认识别器。
 */
async function guessRecognizer(name: string): Promise<string> {
  try {
    const list = await api.fetchRecognizers();
    return guessRecognizerId(name, list.items.map((item) => item.id)) ?? list.default;
  } catch {
    return DEFAULT_RECOGNIZER_ID;
  }
}

function open() {
  reset();
  visible.value = true;
}

function close() {
  visible.value = false;
}

function beforeClose(done: () => void) {
  done();
}

function buildPayload(recognizerId: string): FacePayload {
  const demo = isDemo.value ? facePreset('40109') : null;
  return blankFacePayload({
    ...(demo
      ? {
          tag: demo.tag,
          url: demo.url,
          demo_cut_seconds: Number(form.demo_cut_seconds)
        }
      : {}),
    name: form.name.trim(),
    n_supports: Number(form.n_supports),
    step_m: Number(form.step_m),
    support_spacing_m: Number(form.support_spacing_m),
    algorithms: [...form.algorithms],
    recognizer_id: recognizerId,
    maintenance_start_hour: form.maintenance_enabled ? Number(form.maintenance_start_hour) : 0,
    maintenance_end_hour: form.maintenance_enabled ? Number(form.maintenance_end_hour) : 0
  });
}

async function create() {
  if (!form.name.trim()) {
    errors.value = ['请填写工作面名称'];
    return;
  }
  if (!form.algorithms.length) {
    errors.value = ['请至少选择一个算法'];
    return;
  }
  if (
    form.maintenance_enabled &&
    Number(form.maintenance_start_hour) === Number(form.maintenance_end_hour)
  ) {
    errors.value = ['检修开始和结束时间不能相同；不启用请关闭检修时间'];
    return;
  }
  creating.value = true;
  errors.value = [];
  try {
    // 演示面固定用逐刀快照识别器；现场面按名称猜
    const recognizerId = isDemo.value
      ? facePreset('40109').recognizer_id
      : await guessRecognizer(form.name);
    const payload = buildPayload(recognizerId);
    const saved = await api.createFace(payload);
    visible.value = false;
    ElMessage.success(`已创建 ${saved.id || ''}；请继续配置 OPC`);
    emit('created', saved.id || '');
  } catch (error) {
    errors.value = [error instanceof Error ? error.message : '创建失败'];
  } finally {
    creating.value = false;
  }
}

defineExpose({ open });
</script>

<style scoped>
.algo-group {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 8px;
}

.maint-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.hour-input {
  width: 104px;
}

.maint-sep {
  color: var(--screen-dim);
}

.maint-unit {
  color: var(--screen-dim);
  font-size: 12px;
}

.maint-off {
  color: var(--screen-dim);
  font-size: 12px;
}

.hint {
  margin-top: 4px;
  font-size: 11px;
  line-height: 1.5;
  color: var(--screen-dim);
}
</style>
