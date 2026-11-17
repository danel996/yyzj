import { createRouter, createWebHistory } from 'vue-router';
import * as api from '@/api';

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'faces', component: () => import('@/views/faces/FaceListView.vue') },
    {
      path: '/faces/:faceId',
      name: 'dashboard',
      component: () => import('@/views/dashboard/index.vue'),
      props: true,
      beforeEnter: async (to) => {
        try {
          const detail = await api.fetchFace(String(to.params.faceId));
          if (!detail.loaded) return { name: 'faces' };
        } catch {
          return { name: 'faces' };
        }
        return true;
      }
    },
    // 系统运维已收进根页面的“系统运维”下拉按钮；保留旧地址跳转。
    { path: '/system', redirect: '/' },
    { path: '/:pathMatch(.*)*', redirect: '/' }
  ]
});

export default router;

// 构建产物更新后，旧页面仍可能请求已删除的 chunk：自动刷新一次即可恢复。
// 用 sessionStorage 防止资源持续 404 时无限刷新。
router.onError((error, to) => {
  const message = error instanceof Error ? error.message : String(error);
  if (!/Failed to fetch dynamically imported module|Importing a module script failed/i.test(message)) {
    return;
  }
  if (sessionStorage.getItem('yyzj.chunk-reload')) return;
  sessionStorage.setItem('yyzj.chunk-reload', '1');
  window.location.assign(to?.fullPath || window.location.href);
});

router.afterEach(() => sessionStorage.removeItem('yyzj.chunk-reload'));
