import { createRouter, createWebHashHistory, RouteRecordRaw } from 'vue-router'
import { useUserStore } from '@/store/user'

function hasChatGPTSession(): boolean {
  return false
}

function clearAccessibleCookies(): void {
  const cookies = document.cookie.split(';')
  for (const entry of cookies) {
    const [rawName] = entry.split('=', 1)
    const name = rawName?.trim()
    if (!name) continue
    document.cookie = `${name}=; Path=/; Max-Age=0`
  }
}

const routes: RouteRecordRaw[] = [
  {
    path: '/',
    redirect: '/login'
  },
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/pages/login/index.vue')
  },
  {
    path: '/register',
    name: 'Register',
    component: () => import('@/pages/login/index.vue')
  },
  {
    path: '/login-chatgpt',
    name: 'LoginChatgpt',
    component: () => import('@/pages/login/chatgpt.vue')
  },
  {
    path: '/account',
    name: 'Account',
    component: () => import('@/layouts/index.vue'),
    redirect: '/account/overview',
    children: [
      {
        path: 'overview',
        name: 'Overview',
        component: () => import('@/pages/account/overview.vue'),
        meta: { title: '运维概览', requiresAdmin: true }
      },
      {
        path: 'user',
        name: 'User',
        component: () => import('@/pages/account/user.vue'),
        meta: { title: '用户', requiresAdmin: true }
      },
      {
        path: 'chatgpt',
        name: 'ChatGPT',
        component: () => import('@/pages/account/chatgpt.vue'),
        meta: { title: '上游账号', requiresAdmin: true }
      },
      {
        path: 'gptcar',
        name: 'GptCar',
        component: () => import('@/pages/account/gptcar.vue'),
        meta: { title: '账号池', requiresAdmin: true }
      },
      {
        path: 'logs',
        name: 'Logs',
        component: () => import('@/pages/account/logs.vue'),
        meta: { title: '日志', requiresAdmin: true }
      },
      {
        path: 'announcements',
        name: 'Announcements',
        component: () => import('@/pages/account/announcement.vue'),
        meta: { title: '公告', requiresAdmin: true }
      },
      {
        path: 'proxy',
        name: 'Proxy',
        component: () => import('@/pages/account/proxy.vue'),
        meta: { title: '代理', requiresAdmin: true }
      },
      {
        path: 'scripts',
        name: 'Scripts',
        component: () => import('@/pages/account/scripts.vue'),
        meta: { title: '脚本', requiresAdmin: true }
      },
      {
        path: 'access',
        name: 'AccessControl',
        component: () => import('@/pages/account/access.vue'),
        meta: { title: '访问与安全', requiresAdmin: true }
      },
      {
        path: 'political-moderation',
        name: 'PoliticalModeration',
        component: () => import('@/pages/account/political-moderation.vue'),
        meta: { title: '政治敏感内容屏蔽', requiresAdmin: true }
      },
      {
        path: 'shares',
        name: 'Shares',
        component: () => import('@/pages/account/shares.vue'),
        meta: { title: '我的分享', userOnly: true }
      },
      {
        path: 'connections',
        name: 'Connections',
        component: () => import('@/pages/account/connections.vue'),
        meta: { title: '自动化链接' }
      },
      {
        path: 'profile',
        name: 'Profile',
        component: () => import('@/pages/account/profile.vue'),
        meta: { title: '账户中心', userOnly: true }
      }
    ]
  }
]

const router = createRouter({
  history: createWebHashHistory('/admin/'),
  routes
})

// A deployment can replace lazy-loaded assets while an older tab is open.
// Retry the destination with the current entry point, keeping login cookies.
router.onError((error, to) => {
  const message = error instanceof Error ? error.message : String(error)
  if (!/Failed to fetch dynamically imported module|Importing a module script failed|error loading dynamically imported module|Unable to preload CSS/i.test(message)) {
    console.error(error)
    return
  }
  try {
    const key = 'mirror-route-asset-reload-at'
    const now = Date.now()
    const last = Number(sessionStorage.getItem(key) || 0)
    if (last > now - 60_000 && last <= now) return
    sessionStorage.setItem(key, String(now))
  } catch {
    // Without a persistent retry marker, leave manual refresh available.
    return
  }
  window.history.replaceState(window.history.state, '', router.resolve(to.fullPath).href)
  window.location.reload()
})

// 路由守卫
router.beforeEach(async (to, _from, next) => {
  const userStore = useUserStore()
  const isLoginPage = to.path === '/login' || to.path === '/login-chatgpt'

  if (isLoginPage && !to.query.linuxdo_result && !to.query.linuxdo_error && hasChatGPTSession()) {
    window.location.replace('/chat')
    next(false)
    return
  }

  const authenticated = await userStore.hydrate()
  if (to.meta.userOnly && authenticated && userStore.isAdmin) {
    const oauthReturn = to.name === 'Profile' && (typeof to.query.linuxdo_result === 'string' || typeof to.query.linuxdo_error === 'string')
    next({ name: oauthReturn ? 'AccessControl' : 'Overview', query: oauthReturn ? to.query : undefined, replace: true })
    return
  }
  if (to.meta.requiresAdmin && (!authenticated || !userStore.isAdmin)) {
    clearAccessibleCookies()
    window.location.replace('/admin#/')
    next(false)
    return
  }
  
  if (to.path !== '/login' && to.path !== '/register' && !authenticated) {
    next('/login')
  } else {
    next()
  }
})

export default router
