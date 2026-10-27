/** 数值格式化与等级判断的公共方法 */

/** 空值安全的定点格式化 */
export function fmt(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return '-';
  return Number(value).toFixed(digits);
}

/** 在 [min, max] 内取随机数，保留 digits 位小数 */
export function randomValue(min: number, max: number, digits = 1): number {
  return Number((Math.random() * (max - min) + min).toFixed(digits));
}

/** 0/1/2 等级 → 全局样式类；与告警级别一一对应 */
export function levelClass(level: number): string {
  if (level >= 2) return 'level-2';
  if (level >= 1) return 'level-1';
  return 'level-0';
}

/** 按阈值返回等级：>= danger 为 2，>= warn 为 1 */
export function levelByThreshold(value: number, warn: number, danger: number): number {
  if (value >= danger) return 2;
  if (value >= warn) return 1;
  return 0;
}

/** 支架压力是否为有效读数（移架/未初撑与超量程都算无效） */
export function isValidPressure(value: number | null | undefined, min: number, max: number): boolean {
  return value !== null && value !== undefined && Number.isFinite(value) && value >= min && value <= max;
}

/** 顶栏时间：YYYY-MM-DD HH:mm:ss（加粗等宽字体展示） */
export function formatDateTime(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return (
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ` +
    `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
  );
}

/** 解析「12,35,100」形式的支架号输入 */
export function parseSupportList(text: string, max: number): number[] {
  const nums = text
    .split(/[,，\s]+/)
    .map((s) => Number(s))
    .filter((n) => Number.isInteger(n) && n >= 1 && n <= max);
  return [...new Set(nums)].sort((a, b) => a - b);
}
