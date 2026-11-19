<template>
  <el-dialog
    v-model="visible"
    title="配置 OPC 服务器"
    width="min(760px, 94vw)"
    top="5vh"
    class="step-dialog"
    append-to-body
    :close-on-click-modal="false"
  >
    <div v-loading="loading" class="step-body">
      <div v-if="form.password_configured || detail?.profile.source.configured" class="conn-head">
        <div class="conn-status">
          <el-tag v-if="form.password_configured" size="small" type="info" effect="plain" round>密码已配置</el-tag>
          <el-tag v-if="detail?.profile.source.configured" size="small" type="success" effect="plain" round>已保存</el-tag>
        </div>
      </div>

      <el-form label-position="top" size="small" @submit.prevent>
        <el-form-item label="端点 URL" required>
          <div class="endpoint-row">
            <el-input v-model="endpointInput" class="endpoint" clearable placeholder="opc.tcp://192.168.54.22:60020" />
            <el-button :loading="testing" :disabled="!form.endpoint.trim()" @click="testConnection">测试连接</el-button>
            <el-button @click="advanced = !advanced">{{ advanced ? '收起' : '详细设置' }}</el-button>
          </div>
        </el-form-item>

        <div v-if="advanced" class="detail">
          <div class="detail-title">详细设置</div>
          <div class="form-grid">
            <el-form-item label="IP / 主机" required>
              <el-input v-model="form.host" clearable placeholder="192.168.54.22" @input="syncEndpoint" />
            </el-form-item>
            <el-form-item label="端口" required>
              <el-input v-model="form.port" clearable placeholder="60020" @input="syncEndpoint" />
            </el-form-item>
            <el-form-item label="路径" class="full">
              <el-input v-model="form.path" clearable placeholder="/fan（可选）" @input="syncEndpoint" />
            </el-form-item>
            <el-form-item label="安全策略" class="full">
              <el-select v-model="form.security_policy" style="width: 100%">
                <el-option v-for="policy in securityPolicies" :key="policy" :label="policy" :value="policy" />
              </el-select>
            </el-form-item>
            <el-form-item label="用户名">
              <el-input v-model="form.username" clearable autocomplete="off" placeholder="可选" />
            </el-form-item>
            <el-form-item label="密码">
              <el-input
                v-model="form.password"
                type="password"
                show-password
                autocomplete="new-password"
                :placeholder="form.password_configured ? '留空表示沿用原密码' : '可选'"
              />
            </el-form-item>
            <el-form-item label="命名空间">
              <el-input-number v-model="form.namespace_index" :min="0" style="width: 100%" />
            </el-form-item>
            <el-form-item label="超时 (秒)">
              <el-input-number v-model="form.timeout_seconds" :min="1" style="width: 100%" />
            </el-form-item>
            <el-form-item label="NodeId 模板" class="full">
              <el-input v-model="form.node_id_template" />
            </el-form-item>
            <el-form-item label="支架范围" class="full">
              <div class="range">
                <el-input-number v-model="form.index_start" :min="1" />
                <span>–</span>
                <el-input-number v-model="form.index_end" :min="1" />
                <span>步长</span>
                <el-input-number v-model="form.index_step" :min="1" />
              </div>
            </el-form-item>
            <el-form-item label="点位" class="full">
              <el-input :model-value="form.points.join(' / ')" readonly />
            </el-form-item>
            <el-form-item label="NodeId 后缀" class="full">
              <div class="point-ids">
                <div v-for="point in form.points" :key="point" class="point-row">
                  <span>{{ point }}</span>
                  <el-input v-model="form.point_ids[point]" />
                </div>
              </div>
            </el-form-item>
            <el-form-item label="采集周期 (秒)">
              <el-input-number
                v-model="form.refresh_seconds"
                :min="0.2"
                :step="0.1"
                :disabled="demoPaced"
                style="width: 100%"
              />
              <div class="hint">{{ cadenceText }}</div>
            </el-form-item>
            <el-form-item label="模拟时间步进 (秒)">
              <el-input-number
                v-model="form.time_step_seconds"
                :min="0"
                :step="60"
                :disabled="!isMock || demoPaced"
                style="width: 100%"
              />
              <div class="hint">
                {{ demoPaced
                  ? '已设置演示出刀间隔：业务时钟按历史刀间隔自动推进，此项不生效。'
                  : '仅 mock 可填：每读一次推进的模拟秒数。300 = 5 分钟/次，用于快速跑完识别预热；现场必须为 0。' }}
              </div>
            </el-form-item>
          </div>
        </div>
        <el-form-item v-if="isMock" label="演示出刀间隔 (秒)">
          <el-input-number
            v-model="form.demo_cut_seconds"
            :min="0"
            :max="DEMO_CUT_SECONDS_MAX"
            :step="5"
            style="width: 200px"
          />
          <div class="hint">
            mock 每隔这么多秒出一刀（{{ DEMO_CUT_SECONDS_MIN }}–{{ DEMO_CUT_SECONDS_MAX }} 秒；0 = 不用演示节奏）。
            采集周期自动取 ÷{{ DEMO_POLLS_PER_CUT }}，业务时间按历史刀间隔推进。
            修改后需重启 mock 窗口（opcua_mock_server_40109.bat）才生效。
          </div>
        </el-form-item>
        <el-form-item label="识别器" class="rec-item">
          <el-select v-model="form.recognizer_id" style="width: 100%" :disabled="Boolean(detail?.running)">
            <el-option v-for="item in recognizers" :key="item.id" :label="item.title" :value="item.id">
              <span>{{ item.title }}</span>
              <span class="rec-id">{{ item.id }}</span>
            </el-option>
          </el-select>
          <div class="hint">
            {{ detail?.running
              ? '该工作面 OPC 任务正在运行：请先停止采集再更换识别器。'
              : '更换识别器后识别状态重置（旧状态改名备份），刀号接着库里的标定往下编。' }}
          </div>
        </el-form-item>
      </el-form>

      <div v-if="testResult" class="test-result" :class="{ bad: !testResult.ok }">
        <b>{{ testResult.ok ? '连接成功' : '连接失败' }}</b>
        <span v-if="testResult.ok && testResult.tested_support !== undefined"> · 已读取第 {{ testResult.tested_support }} 号支架</span>
        <span v-if="testResult.ok && (testResult.tested_supports?.length ?? 0) > 1">
          · 抽查 {{ testResult.tested_supports?.join(' / ') }} 号
        </span>
        <div v-if="testResult.error">{{ testResult.error }}</div>
        <div v-if="testResult.sample">
          左前：{{ sampleValue('左前立柱压力') }} MPa，右前：{{ sampleValue('右前立柱压力') }} MPa
        </div>
        <div v-if="namespaceText" class="ns-line">{{ namespaceText }}</div>
        <div v-if="testResult.samples?.length" class="sample-table">
          <div class="sample-row sample-head">
            <span>支架</span>
            <span>点位</span>
            <span>值</span>
            <span>类型</span>
            <span>状态</span>
            <span>源时间</span>
          </div>
          <div
            v-for="item in testResult.samples"
            :key="`${item.support}-${item.point}`"
            class="sample-row"
            :class="{ bad: item.error }"
          >
            <span>{{ item.support }}</span>
            <span :title="item.node_id">{{ item.point }}</span>
            <span>{{ formatSample(item.value) }}</span>
            <span>{{ item.data_type || '-' }}</span>
            <span>{{ item.status || '-' }}</span>
            <span>{{ item.source_timestamp || '-' }}</span>
          </div>
        </div>
        <div v-if="numericTypeNote" class="type-note">{{ numericTypeNote }}</div>
        <div v-for="item in testResult.warnings" :key="item" class="warn">{{ item }}</div>
      </div>
    </div>

    <template #footer>
      <el-button size="small" @click="visible = false">取消</el-button>
      <el-button size="small" type="primary" :loading="saving" @click="save">保存并锁定</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus';
import * as api from '@/api';
import type { FaceDetail, OpcTestResult, ProfileSource, RecognizerOption } from '@/api/types';
import {
  DEMO_CUT_SECONDS_MAX,
  DEMO_CUT_SECONDS_MIN,
  DEMO_POLLS_PER_CUT,
  demoRefreshSeconds
} from '../faceDefaults';

const emit = defineEmits<{ (event: 'saved', id: string): void }>();

const SECURITY_POLICIES = [
  'None',
  'Basic128Rsa15',
  'Basic256',
  'Basic256Sha256',
  'Aes128_Sha256_RsaOaep',
  'Aes256_Sha256_RsaPss'
];

const visible = ref(false);
const loading = ref(false);
const saving = ref(false);
const testing = ref(false);
const advanced = ref(false);
const faceId = ref('');
const detail = ref<FaceDetail | null>(null);
const testResult = ref<OpcTestResult | null>(null);
const recognizers = ref<RecognizerOption[]>([]);

const form = reactive({
  endpoint: '',
  host: '',
  port: '60020',
  path: '',
  namespace_index: 2,
  timeout_seconds: 15,
  node_id_template: '',
  index_start: 1,
  index_end: 172,
  index_step: 1,
  points: [] as string[],
  point_ids: {} as Record<string, string>,
  refresh_seconds: 60,
  time_step_seconds: 0,
  demo_cut_seconds: 0,
  recognizer_id: '',
  security_policy: 'None',
  username: '',
  password: '',
  password_configured: false
});

const securityPolicies = SECURITY_POLICIES;

const isMock = computed(() => detail.value?.profile.source.tag === 'mock');

/** mock 每刀保持的秒数（与 mock_opcua.py 的 --hold-seconds 默认值一致）。 */
const MOCK_HOLD_SECONDS = 10;

/** mock 面设置了演示出刀间隔：采集周期/模拟步进由后端推算，界面只读。 */
const demoPaced = computed(() => isMock.value && Number(form.demo_cut_seconds) > 0);

watch(
  () => form.demo_cut_seconds,
  (value) => {
    if (demoPaced.value) {
      form.refresh_seconds = demoRefreshSeconds(Number(value));
      form.time_step_seconds = 0;
    }
  }
);

const cadenceText = computed(() => {
  const refresh = Number(form.refresh_seconds) || 0;
  if (!isMock.value) {
    return `每 ${refresh || '-'} 秒读取一次；现场建议 ≥ 60 秒，且不允许小于 1 秒。`;
  }
  if (demoPaced.value) {
    return `由演示出刀间隔推算：每 ${refresh} 秒读取一次（每刀约 ${DEMO_POLLS_PER_CUT} 次）。`;
  }
  return (
    `每 ${refresh || '-'} 秒读取一次；mock 回放真实数据，每刀默认保持 ${MOCK_HOLD_SECONDS} 秒。` +
    '识别需要连续两次读到同一帧，采集周期应不超过保持秒数的 1/3（mock 可用 --hold-seconds 调整）。'
  );
});

function parseEndpoint(raw: string) {
  const match = /^opc\.tcp:\/\/(\[[^\]]+\]|[^/:]+):(\d+)(\/.*)?$/i.exec(String(raw || '').trim());
  if (match) return { host: match[1], port: match[2], path: match[3] || '' };
  return { host: '', port: '60020', path: '' };
}

const endpointInput = computed({
  get: () => form.endpoint,
  set: (value: string) => {
    form.endpoint = value;
    const parsed = parseEndpoint(value);
    form.host = parsed.host;
    form.port = parsed.port;
    form.path = parsed.path;
  }
});

function syncEndpoint() {
  const host = form.host.trim();
  const port = form.port.trim();
  const path = form.path.trim();
  if (!host || !port) {
    form.endpoint = '';
    return;
  }
  form.endpoint = `opc.tcp://${host}:${port}${path.startsWith('/') || !path ? path : `/${path}`}`;
}

async function open(id: string) {
  visible.value = true;
  faceId.value = id;
  loading.value = true;
  detail.value = null;
  testResult.value = null;
  advanced.value = false;
  try {
    const [data, list] = await Promise.all([api.fetchFace(id), api.fetchRecognizers()]);
    detail.value = data;
    recognizers.value = list.items;
    const source = data.profile.source;
    const parsed = parseEndpoint(source.url);
    Object.assign(form, {
      endpoint: source.url,
      host: parsed.host,
      port: parsed.port,
      path: parsed.path,
      namespace_index: source.namespace_index,
      timeout_seconds: source.timeout_seconds,
      node_id_template: source.node_id_template,
      index_start: source.index_start,
      index_end: source.index_end,
      index_step: source.index_step,
      points: [...(source.points || [])],
      point_ids: { ...(source.point_ids || {}) },
      refresh_seconds: source.refresh_seconds,
      time_step_seconds: source.time_step_seconds || 0,
      demo_cut_seconds: source.demo_cut_seconds || 0,
      recognizer_id: data.profile.recognizer.id || list.default,
      security_policy: source.security_policy || 'None',
      username: source.username || '',
      password: '',
      password_configured: Boolean(source.password_configured)
    });
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '工作面加载失败');
    visible.value = false;
  } finally {
    loading.value = false;
  }
}

function buildSource(): ProfileSource {
  if (!detail.value) throw new Error('工作面未加载');
  return {
    ...detail.value.profile.source,
    url: form.endpoint.trim(),
    namespace_index: Number(form.namespace_index),
    timeout_seconds: Number(form.timeout_seconds),
    node_id_template: form.node_id_template,
    index_start: Number(form.index_start),
    index_end: Number(form.index_end),
    index_step: Number(form.index_step),
    points: [...form.points],
    point_ids: { ...form.point_ids },
    refresh_seconds: Number(form.refresh_seconds),
    time_step_seconds: isMock.value && !demoPaced.value ? Number(form.time_step_seconds) : 0,
    demo_cut_seconds: isMock.value ? Number(form.demo_cut_seconds) || 0 : 0,
    enabled: true,
    security_policy: form.security_policy,
    username: form.username.trim(),
    password: form.password,
    configured: true
  };
}

function sampleValue(key: string): string {
  const value = testResult.value?.sample?.[key];
  if (value === null || value === undefined || value === '') return '-';
  const number = Number(value);
  return Number.isFinite(number) ? number.toFixed(2) : String(value);
}

function formatSample(value: unknown): string {
  if (value === null || value === undefined || value === '') return '-';
  const number = Number(value);
  return Number.isFinite(number) ? number.toFixed(2) : String(value);
}

const NUMERIC_DATA_TYPES = new Set([
  'SByte', 'Byte', 'Int16', 'UInt16', 'Int32', 'UInt32',
  'Int64', 'UInt64', 'Float', 'Double'
]);
const numericTypeNote = computed(() => {
  const types = [...new Set(
    (testResult.value?.samples || [])
      .map((item) => item.data_type)
      .filter((type): type is string =>
        typeof type === 'string' && NUMERIC_DATA_TYPES.has(type))
  )];
  if (!types.length) return '';
  return `压力点位允许 String 或数值类型；当前读取到 ${types.join(' / ')}，平台按数值读取；mock 演示面为 String。`;
});

const namespaceText = computed(() => {
  const list = testResult.value?.namespaces;
  if (!list?.length) return '';
  return list.map((item) => `ns=${item.index}: ${item.uri}`).join('  ·  ');
});

function validate(): string {
  if (!form.endpoint.trim().startsWith('opc.tcp://')) return '端点 URL 必须以 opc.tcp:// 开头';
  const count = Math.floor((Number(form.index_end) - Number(form.index_start)) / Number(form.index_step)) + 1;
  if (count !== detail.value?.profile.n_supports) {
    return `支架范围实际 ${count} 个，与工作面支架数 ${detail.value?.profile.n_supports} 不一致`;
  }
  const demoCut = Number(form.demo_cut_seconds) || 0;
  if (isMock.value && demoCut > 0 && (demoCut < DEMO_CUT_SECONDS_MIN || demoCut > DEMO_CUT_SECONDS_MAX)) {
    return `演示出刀间隔须在 ${DEMO_CUT_SECONDS_MIN}–${DEMO_CUT_SECONDS_MAX} 秒，或填 0 不用演示节奏`;
  }
  return '';
}

async function testConnection() {
  const error = validate();
  if (error) {
    ElMessage.warning(error);
    return;
  }
  testing.value = true;
  testResult.value = null;
  try {
    testResult.value = await api.testOpc(buildSource());
  } catch (error) {
    testResult.value = {
      ok: false,
      connected: false,
      warnings: [],
      error: error instanceof Error ? error.message : '测试失败'
    };
  } finally {
    testing.value = false;
  }
}

async function save() {
  const error = validate();
  if (error) {
    ElMessage.warning(error);
    return;
  }
  if (!detail.value) return;
  const oldRecognizer = detail.value.profile.recognizer.id || '';
  const recognizerChanged = Boolean(form.recognizer_id) && form.recognizer_id !== oldRecognizer;
  if (recognizerChanged) {
    try {
      await ElMessageBox.confirm(
        `将识别器由 ${oldRecognizer || '默认'} 更换为 ${form.recognizer_id}。
` +
          '识别状态会重置（旧 state 改名备份），刀号接着库里的标定往下编。确认更换？',
        '更换识别器',
        { type: 'warning', confirmButtonText: '确认更换', cancelButtonText: '取消' }
      );
    } catch {
      return;
    }
  }
  saving.value = true;
  try {
    const payload = {
      ...detail.value.profile,
      revision: detail.value.revision,
      source: buildSource(),
      recognizer: {
        ...detail.value.profile.recognizer,
        id: form.recognizer_id || detail.value.profile.recognizer.id
      }
    };
    const saved = await api.updateFace(faceId.value, payload);
    ElMessage.success(
      saved.restart_required?.length
        ? 'OPC 配置已保存；重启 serve 后加载新工作面'
        : 'OPC 配置已保存并锁定'
    );
    visible.value = false;
    emit('saved', faceId.value);
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '保存失败');
  } finally {
    saving.value = false;
  }
}

defineExpose({ open });
</script>

<style scoped>
.rec-id {
  float: right;
  margin-left: 12px;
  color: #8a94a6;
  font-size: 11px;
}

.hint {
  margin-top: 4px;
  font-size: 11px;
  line-height: 1.5;
  color: #8a94a6;
}

.step-body {
  max-height: 68vh;
  overflow-y: auto;
  padding-right: 4px;
}

.conn-head {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 9px 12px;
  margin-bottom: 12px;
  border: 1px solid var(--screen-border-soft);
  border-radius: 8px;
  background: rgba(18, 45, 77, 0.5);
}

.conn-status {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--screen-text);
  font-size: 12px;
}

.endpoint-row {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
}

.endpoint {
  flex: 1;
  min-width: 0;
}

.endpoint :deep(.el-input__inner) {
  font-family: var(--screen-mono);
}

.detail {
  margin-bottom: 8px;
  padding: 10px 12px 0;
  border: 1px solid var(--screen-border-soft);
  border-radius: 8px;
  background: rgba(8, 22, 38, 0.55);
}

.detail-title {
  margin-bottom: 8px;
  font-size: 12px;
  font-weight: 600;
  color: var(--screen-dim);
}

.form-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0 12px;
}

.form-grid .full {
  grid-column: 1 / -1;
}

.range {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--screen-dim);
}

.point-ids {
  display: flex;
  flex-direction: column;
  gap: 6px;
  width: 100%;
}

.point-row {
  display: grid;
  grid-template-columns: 120px 1fr;
  gap: 8px;
  align-items: center;
  color: #cfe8ff;
  font-size: 12px;
}

.test-result {
  margin-top: 4px;
  padding: 8px 10px;
  border: 1px solid rgba(102, 187, 106, 0.5);
  border-radius: 6px;
  background: rgba(102, 187, 106, 0.12);
  color: #b9f6ca;
  font-size: 12px;
  line-height: 1.7;
}

.test-result.bad {
  border-color: rgba(255, 82, 82, 0.5);
  background: rgba(255, 82, 82, 0.12);
  color: #ff8a80;
}

.test-result .warn {
  color: #ffcc80;
}

.test-result .ns-line {
  margin-top: 4px;
  color: #90caf9;
  font-family: Consolas, monospace;
  font-size: 11px;
  word-break: break-all;
}

.test-result .type-note {
  margin-top: 4px;
  color: #90caf9;
  font-size: 11px;
}

.sample-table {
  margin-top: 6px;
  border: 1px solid rgba(144, 202, 249, 0.2);
  border-radius: 4px;
  overflow-x: auto;
}

.sample-row {
  display: grid;
  grid-template-columns: 44px 92px 64px 56px 64px minmax(140px, 1fr);
  gap: 6px;
  padding: 3px 6px;
  font-size: 11px;
  white-space: nowrap;
  border-top: 1px solid rgba(144, 202, 249, 0.1);
}

.sample-row:first-child {
  border-top: 0;
}

.sample-row.sample-head {
  color: #78909c;
  background: rgba(144, 202, 249, 0.06);
}

.sample-row.bad {
  color: #ff8a80;
}

@media (max-width: 640px) {
  .form-grid {
    grid-template-columns: 1fr;
  }

  .endpoint-row {
    flex-wrap: wrap;
  }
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
