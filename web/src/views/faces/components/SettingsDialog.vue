<template>
  <el-dialog
    v-model="visible"
    title="设置"
    width="min(900px, 94vw)"
    top="8vh"
    class="settings-dialog"
    append-to-body
    :close-on-click-modal="false"
  >
    <div class="settings-body">
      <SystemConfigPanel />
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import SystemConfigPanel from '@/views/system/SystemConfigPanel.vue';

const props = defineProps<{ modelValue: boolean }>();

const emit = defineEmits<{
  (event: 'update:modelValue', value: boolean): void;
}>();

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value)
});
</script>

<style scoped>
.settings-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding-right: 4px;
}

:global(.settings-dialog.el-dialog) {
  display: flex;
  flex-direction: column;
  height: 72vh;
  max-height: 86vh;
  padding: 0;
  background: linear-gradient(180deg, #0a1f3d 0%, #070f1a 100%);
  border: 1px solid var(--screen-accent);
  border-radius: 10px;
  box-shadow: 0 0 30px rgba(0, 0, 0, 0.6);
  overflow: hidden;
}

:global(.settings-dialog .el-dialog__header) {
  flex: 0 0 auto;
  margin: 0;
  padding: 13px 20px;
  border-bottom: 1px solid var(--screen-border-soft);
}

:global(.settings-dialog .el-dialog__title) {
  color: var(--screen-accent);
  font-size: 15px;
  letter-spacing: 0.5px;
}

:global(.settings-dialog .el-dialog__headerbtn) {
  top: 10px;
  right: 12px;
}

:global(.settings-dialog .el-dialog__headerbtn .el-dialog__close) {
  color: var(--screen-dim);
}

:global(.settings-dialog .el-dialog__body) {
  flex: 1;
  min-height: 0;
  padding: 14px 18px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
</style>
