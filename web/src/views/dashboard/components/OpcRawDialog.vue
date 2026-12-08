<template>
  <el-dialog
    v-model="visible"
    title="OPC 原始数据 / 冻结体检"
    width="1100px"
    destroy-on-close
    @open="load"
  >
    <div v-if="loading" class="empty">正在读取 OPC 分钟数据…</div>
    <div v-else-if="error" class="empty err">{{ error }}</div>
    <template v-else>
      <el-alert
        v-if="fp?.frozen"
        type="error"
        show-icon
        :closable="false"
        class="freeze-alert"
        title="数据源疑似冻结：采集在正常写库，但压力快照长时间不变"
      >
        <div class="freeze-detail">
          窗口内 <b>{{ fp.rows }}</b> 行有 <b>{{ fp.distinct }}</b> 种快照；
          最新快照已连续 <b>{{ fp.unchanged_minutes }}</b> 分钟不变。
          判刀需要 1 分钟降压 ≥ 2.5 MPa，冻结时无法满足，`cuts` 不会增长。请检查 OPC 服务端 / 网关 / PLC 是否刷新。
        </div>
      </el-alert>
      <el-alert
        v-else-if="fp && fp.distinct > 0"
        type="success"
        show-icon
        :closable="false"
        class="freeze-alert"
        :title="`数据源正常：窗口内 ${fp.rows} 行有 ${fp.distinct} 种快照`"
      />

      <div class="toolbar">
        <span class="hint">显示最近 {{ rows.length }} 条（每 5 个支架抽 1 个展示，完整数据可用 /opc/minutes 导出）</span>
        <el-button size="small" :loading="loading" @click="load">刷新</el-button>
      </div>

      <el-table :data="rows" size="small" height="440" border v-loading="loading">
        <el-table-column prop="minute" label="分钟" width="170" />
        <el-table-column label="支架数" width="90">
          <template #default="{ row }">{{ row.left.length }}</template>
        </el-table-column>
        <el-table-column label="左前最小" width="100">
          <template #default="{ row }">{{ stat(row.left, 'min') }}</template>
        </el-table-column>
        <el-table-column label="左前最大" width="100">
          <template #default="{ row }">{{ stat(row.left, 'max') }}</template>
        </el-table-column>
        <el-table-column label="左前均值" width="100">
          <template #default="{ row }">{{ stat(row.left, 'avg') }}</template>
        </el-table-column>
        <el-table-column label="右前最小" width="100">
          <template #default="{ row }">{{ stat(row.right, 'min') }}</template>
        </el-table-column>
        <el-table-column label="右前最大" width="100">
          <template #default="{ row }">{{ stat(row.right, 'max') }}</template>
        </el-table-column>
        <el-table-column label="左前采样（每 5 取 1）" min-width="260">
          <template #default="{ row }">
            <span class="mono">{{ sample(row.left) }}</span>
          </template>
        </el-table-column>
      </el-table>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue';
import * as api from '@/api';
import type { OpcFingerprint, OpcMinuteRow } from '@/api/types';

/**
 * OPC 原始数据查看 + 冻结体检。
 * 冻结判定在后端 /opc/fingerprint 完成（只回指纹，不把 221 路数组传给浏览器）；
 * 本对话框只展示原始行，供操作员核对“有数据但值不变”的情况。
 */
const props = defineProps<{ modelValue: boolean; faceId: string }>();
const emit = defineEmits<{ (event: 'update:modelValue', value: boolean): void }>();

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value)
});

const fp = ref<OpcFingerprint | null>(null);
const rows = ref<OpcMinuteRow[]>([]);
const loading = ref(false);
const error = ref('');

async function load() {
  loading.value = true;
  error.value = '';
  try {
    const [health, data] = await Promise.all([
      api.fetchOpcFingerprint(6),
      api.fetchOpcMinutes(undefined, undefined, 300)
    ]);
    fp.value = health;
    rows.value = data.items;
  } catch (err) {
    error.value = err instanceof Error ? err.message : '读取 OPC 数据失败';
  } finally {
    loading.value = false;
  }
}

type Stat = 'min' | 'max' | 'avg';
function stat(values: Array<number | null>, kind: Stat): string {
  const nums = values.filter((v): v is number => typeof v === 'number' && Number.isFinite(v));
  if (!nums.length) return '-';
  if (kind === 'min') return Math.min(...nums).toFixed(1);
  if (kind === 'max') return Math.max(...nums).toFixed(1);
  return (nums.reduce((a, b) => a + b, 0) / nums.length).toFixed(1);
}

function sample(values: Array<number | null>): string {
  return values
    .filter((_, i) => i % 5 === 0)
    .slice(0, 12)
    .map((v) => (v === null ? '-' : v.toFixed(1)))
    .join(' ');
}
</script>

<style scoped>
.freeze-alert {
  margin-bottom: 12px;
}
.freeze-detail {
  line-height: 1.7;
}
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}
.hint {
  color: #8a94a6;
  font-size: 12px;
}
.empty {
  padding: 28px 0;
  text-align: center;
  color: #8a94a6;
}
.empty.err {
  color: #f56c6c;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
</style>
