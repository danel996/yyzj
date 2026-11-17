/** 首页子组件共享的轻量类型。 */
export interface CheckItem {
  key: 'serve' | 'trainer' | 'mock' | 'data';
  name: string;
  ok: boolean;
  text: string;
  meta: string;
}

