<template>
  <div class="empty-wrap">
    <section class="guide">
      <div class="g-head">
        <div class="g-main">
          <div class="g-title"><span class="g-icon">◈</span>还没有工作面，4 步完成首次部署</div>
          <div class="g-sub">
            工作面是本系统的最小监控单元，一个工作面 = 一组液压支架 + 一个 OPC UA 数据源 + 一套切刀模型。
            按下面四步配置后即可进入大屏。
          </div>
        </div>
        <div class="g-actions">
          <button type="button" class="btn primary lg" @click="emit('create')">+ 新建第一个工作面</button>
        </div>
      </div>

      <div class="steps">
        <article class="step">
          <span class="num">01</span>
          <div class="s-title">新建工作面</div>
          <div class="s-desc">
            填写<em>名称、支架数量、每刀推进</em>；工作面 id 由系统自动生成。<br />
            保存后身份与结构参数锁定，只能删除后重建。
          </div>
        </article>

        <article class="step">
          <span class="num">02</span>
          <div class="s-title">配置 OPC 服务器</div>
          <div class="s-desc">
            填写<em>端点 URL</em> 并测试连接；详细设置里配置命名空间、NodeId 模板、
            支架范围与采集周期。保存后 OPC 参数锁定。
          </div>
        </article>

        <article class="step">
          <span class="num">03</span>
          <div class="s-title">导入历史数据</div>
          <div class="s-desc">
            上传历史 <em>xlsx</em>，系统识别支架数与刀数，并给出起始刀号、起始距离建议。
            支架数必须与工作面一致。
          </div>
        </article>

        <article class="step">
          <span class="num">04</span>
          <div class="s-title">训练模型</div>
          <div class="s-desc">
            导入历史后自动提交训练，训练器会自动启动。所选算法全部就绪后，
            从页面右上角“进入大屏”查看实时曲线与下一刀预测。
          </div>
        </article>
      </div>

      <div class="g-foot">
        <div class="label">{{ checkLabel }}</div>
        <div class="checks">
          <div v-for="check in checks" :key="check.key" class="ck">
            <i class="dot" :class="check.ok ? 'safe' : 'idle'"></i>
            <span class="n">{{ check.name }}</span>
            <span class="v">{{ check.text }}</span>
          </div>
          <div v-if="!checks.length" class="ck">
            <i class="dot idle"></i><span class="n">系统自检</span><span class="v">读取中…</span>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import type { CheckItem } from './types';

const props = defineProps<{ checks: CheckItem[] }>();

const emit = defineEmits<{
  (event: 'create'): void;
  (event: 'ops'): void;
}>();

const checkLabel = computed(() => {
  if (!props.checks.length || props.checks.some((check) => check.text === '读取中')) {
    return '系统自检 · 读取中…';
  }
  // 模拟数据源是可选环境，不参与“是否就绪”的判断。
  const required = props.checks.filter((check) => check.key !== 'mock');
  const failed = required.filter((check) => !check.ok).length;
  return failed ? `系统自检 · ${failed} 项未就绪` : '系统自检 · 环境正常，可以开始配置';
});
</script>

<style scoped>
.empty-wrap {
  flex: 1;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 16px;
  min-height: 0;
  padding-top: 6px;
}

.guide {
  border: 1px solid rgba(79, 195, 247, 0.28);
  border-radius: 12px;
  overflow: hidden;
  background: linear-gradient(170deg, rgba(13, 42, 72, 0.92), rgba(6, 16, 28, 0.95));
  box-shadow: 0 18px 40px rgba(0, 0, 0, 0.35);
  position: relative;
}

.guide::before {
  content: '';
  position: absolute;
  top: 0;
  left: 22%;
  right: 22%;
  height: 2px;
  background: linear-gradient(90deg, transparent, var(--screen-accent), transparent);
}

.g-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 30px;
  padding: 24px 32px 20px;
  border-bottom: 1px solid rgba(30, 58, 90, 0.8);
}

.g-main {
  min-width: 0;
}

.g-title {
  display: flex;
  align-items: center;
  gap: 11px;
  font-size: 22px;
  letter-spacing: 0.5px;
  color: #fff;
}

.g-icon {
  width: 34px;
  height: 34px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 1px solid rgba(79, 195, 247, 0.45);
  border-radius: 9px;
  background: rgba(79, 195, 247, 0.12);
  color: var(--screen-accent);
  font-size: 17px;
  flex: 0 0 auto;
}

.g-sub {
  margin-top: 9px;
  max-width: 860px;
  font-size: 12px;
  line-height: 1.8;
  color: #8fc7ee;
}

.g-actions {
  display: flex;
  gap: 10px;
  flex: 0 0 auto;
  padding-top: 4px;
}

.steps {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.step {
  position: relative;
  padding: 22px 26px 20px;
  border-right: 1px solid rgba(30, 58, 90, 0.8);
}

.step:last-child {
  border-right: none;
}

.step::after {
  content: '';
  position: absolute;
  right: -13px;
  top: 50%;
  width: 16px;
  height: 16px;
  margin-top: -9px;
  border-right: 1px solid rgba(79, 195, 247, 0.35);
  border-top: 1px solid rgba(79, 195, 247, 0.35);
  transform: rotate(45deg);
  background: #0a2038;
  z-index: 2;
  pointer-events: none;
}

.step:last-child::after {
  display: none;
}

.num {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 23px;
  border: 1px solid rgba(79, 195, 247, 0.35);
  border-radius: 5px;
  background: rgba(79, 195, 247, 0.08);
  color: var(--screen-accent);
  font-family: var(--screen-mono);
  font-size: 12px;
}

.s-title {
  margin-top: 14px;
  font-size: 15px;
  color: #fff;
  letter-spacing: 0.3px;
}

.s-desc {
  min-height: 72px;
  margin-top: 9px;
  font-size: 11px;
  line-height: 1.9;
  color: #8fb6d4;
}

.s-desc em {
  font-style: normal;
  color: #cfe8ff;
}

.g-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  padding: 15px 32px 17px;
  border-top: 1px solid rgba(30, 58, 90, 0.8);
  background: rgba(6, 18, 32, 0.75);
}

.g-foot .label {
  font-size: 11px;
  color: #7fa7c9;
  letter-spacing: 0.5px;
  white-space: nowrap;
}

.checks {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 24px;
}

.ck {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 11px;
  color: #cfe8ff;
  white-space: nowrap;
}

.ck .n {
  color: #7fa7c9;
}

.ck .v {
  font-family: var(--screen-mono);
  font-size: 10px;
  color: #6f97b8;
}

.dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  display: inline-block;
  flex: 0 0 auto;
  background: #5b7794;
}

.dot.safe {
  background: var(--screen-safe);
  box-shadow: 0 0 6px var(--screen-safe);
}

.dot.idle {
  background: #5b7794;
}

.dot.cyan {
  background: var(--screen-accent);
  box-shadow: 0 0 6px var(--screen-accent);
}

.hintbar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 11px 16px;
  border: 1px dashed rgba(79, 195, 247, 0.24);
  border-radius: 8px;
  background: rgba(79, 195, 247, 0.05);
  color: #8fc7ee;
  font-size: 11px;
}

.hintbar span {
  flex: 1;
  min-width: 0;
}

.hintbar b {
  color: var(--screen-accent);
}

.hint-action {
  border: none;
  background: transparent;
  color: var(--screen-accent);
  font-size: 11px;
  font-family: inherit;
  white-space: nowrap;
  cursor: pointer;
  padding: 0;
}

.hint-action:hover,
.hint-action:focus-visible {
  text-decoration: underline;
  outline: none;
}

.docs {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.doc {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 14px 16px;
  border: 1px solid rgba(30, 58, 90, 0.9);
  border-radius: 9px;
  background: rgba(9, 24, 40, 0.6);
  color: inherit;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  min-width: 0;
}

.doc:hover,
.doc:focus-visible {
  border-color: rgba(79, 195, 247, 0.5);
  background: rgba(18, 45, 77, 0.55);
  outline: none;
}

.doc .ic {
  width: 30px;
  height: 30px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 1px solid rgba(79, 195, 247, 0.28);
  border-radius: 7px;
  background: rgba(79, 195, 247, 0.08);
  color: var(--screen-accent);
  font-size: 13px;
  flex: 0 0 auto;
}

.doc .tx {
  flex: 1;
  min-width: 0;
  display: block;
}

.doc .t {
  display: block;
  font-size: 12px;
  color: var(--screen-text);
}

.doc .d {
  display: block;
  margin-top: 4px;
  font-size: 10px;
  color: #7fa7c9;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.doc .ar {
  font-size: 11px;
  color: #6f9bc0;
  white-space: nowrap;
}

.btn {
  font-family: inherit;
  font-size: 12px;
  border-radius: 8px;
  padding: 8px 15px;
  border: 1px solid rgba(79, 195, 247, 0.42);
  background: rgba(79, 195, 247, 0.1);
  color: var(--screen-accent);
  white-space: nowrap;
  cursor: pointer;
}

.btn:hover,
.btn:focus-visible {
  background: rgba(79, 195, 247, 0.2);
  outline: none;
  box-shadow: 0 0 0 2px rgba(79, 195, 247, 0.35);
}

.btn.primary {
  background: linear-gradient(180deg, #2fa8e0, #1878ad);
  border-color: var(--screen-accent);
  color: #fff;
  font-weight: 600;
  box-shadow: 0 0 14px rgba(79, 195, 247, 0.35), inset 0 1px 0 rgba(255, 255, 255, 0.25);
}

.btn.ghost {
  background: transparent;
  border-color: var(--screen-border-soft);
  color: var(--screen-dim);
}

.btn.lg {
  padding: 11px 22px;
  font-size: 13px;
  border-radius: 9px;
}

@media (max-width: 1440px) {
  .g-head {
    flex-direction: column;
    gap: 14px;
  }

  .g-actions {
    padding-top: 0;
  }

  .steps {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .g-foot {
    align-items: flex-start;
    flex-direction: column;
    gap: 10px;
  }
}

@media (max-width: 1100px) {
  .steps {
    grid-template-columns: 1fr;
  }

  .step {
    border-right: none;
    border-bottom: 1px solid rgba(30, 58, 90, 0.8);
  }

  .step:last-child {
    border-bottom: none;
  }

  .step::after {
    display: none;
  }

  .docs {
    grid-template-columns: 1fr;
  }
}
</style>
