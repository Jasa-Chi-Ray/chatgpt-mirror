import { useUserStore } from '@/store/user'
import { MessagePlugin } from 'tdesign-vue-next'
import router from '@/router'

const normalizeUrl = (url: string) => {
  const [path, query] = url.split('?', 2)
  const normalizedPath = (() => {
    if (path === '/0x/user') return '/0x/user/'
    if (path === '/0x/chatgpt') return '/0x/chatgpt/'
    if (path === '/0x/chatgpt/car') return '/0x/chatgpt/car'
    return path
  })()

  return query ? `${normalizedPath}?${query}` : normalizedPath
}

const extractErrorMessage = (error: any): string => {
  if (!error) return '请求失败'
  if (typeof error.message === 'string' && error.message.trim()) return error.message
  if (typeof error.detail === 'string' && error.detail.trim()) return error.detail
  if (Array.isArray(error.non_field_errors) && error.non_field_errors.length > 0) {
    return String(error.non_field_errors[0])
  }

  for (const [key, value] of Object.entries(error)) {
    if (Array.isArray(value) && value.length > 0) {
      return `${key}: ${value[0]}`
    }
    if (typeof value === 'string' && value.trim()) {
      return `${key}: ${value}`
    }
  }

  return '请求失败'
}

const parseResponseBody = async (response: Response) => {
  if (response.status === 204) return null

  const contentType = response.headers.get('content-type') || ''
  const text = await response.text()

  if (!text) return null

  if (contentType.includes('application/json')) {
    try {
      return JSON.parse(text)
    } catch {
      return { message: '接口返回了无效 JSON' }
    }
  }

  const plainText = text.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim()
  return {
    message: plainText || `接口返回了非 JSON 响应 (${response.status})`
  }
}

type RequestOptions = { timeoutMs?: number; quiet?: boolean }

const request = async (url: string, method = 'GET', body?: any, options: RequestOptions = {}) => {
  const userStore = useUserStore()

  const headers: Record<string, string> = {
    'Content-Type': 'application/json'
  }

  const csrfToken =
    userStore.csrfToken || document.cookie.match(/(?:^|; )csrftoken=([^;]*)/)?.[1]
  if (csrfToken && !['GET', 'HEAD', 'OPTIONS'].includes(method.toUpperCase())) {
    headers['X-CSRFToken'] = decodeURIComponent(csrfToken)
  }

  const controller = options.timeoutMs ? new AbortController() : null
  const timer = controller ? setTimeout(() => controller.abort(), options.timeoutMs) : null
  try {
    const response = await fetch(normalizeUrl(url), {
      method,
      headers,
      ...(controller ? { signal: controller.signal } : {}),
      body: body ? JSON.stringify(body) : undefined
    })

    const data = await parseResponseBody(response)
    if (data?.csrf_token) {
      userStore.setCsrfToken(data.csrf_token)
    }

    if (response.status === 401) {
      await userStore.logout()
      await router.replace('/login')
      return null
    }

    if (response.status === 403) {
      if (!options.quiet) MessagePlugin.error(extractErrorMessage(data || { message: '没有权限' }))
      return null
    }

    if (response.status === 500) {
      if (!options.quiet) MessagePlugin.error('系统异常')
      return null
    }

    if (!response.ok) {
      const error = data || { message: `请求失败 (${response.status})` }
      if (!options.quiet) MessagePlugin.error(extractErrorMessage(error))
      return null
    }

    return data
  } catch (error) {
    if (!options.quiet) MessagePlugin.error(controller?.signal.aborted ? '请求超时，请重试' : '网络错误')
    return null
  } finally {
    if (timer !== null) clearTimeout(timer)
  }
}

export default request
