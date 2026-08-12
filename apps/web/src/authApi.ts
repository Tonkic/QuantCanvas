import { apiRequest } from './api'
import type { ExchangeBalances, ExchangeCatalogueItem, ExchangeCredential, ExchangeId, User } from './types'

export const authApi = {
  status: () => apiRequest<{ setup_required: boolean }>('/api/auth/status'),
  me: () => apiRequest<User>('/api/auth/me'),
  bootstrap: (username: string, password: string) => apiRequest<User>('/api/auth/bootstrap', {
    method: 'POST', body: JSON.stringify({ username, password }),
  }),
  login: (username: string, password: string) => apiRequest<{ user: User }>('/api/auth/login', {
    method: 'POST', body: JSON.stringify({ username, password }),
  }),
  logout: () => apiRequest<{ ok: boolean }>('/api/auth/logout', { method: 'POST' }),
  users: () => apiRequest<User[]>('/api/admin/users'),
  createUser: (username: string, password: string, role: User['role']) => apiRequest<User>('/api/admin/users', {
    method: 'POST', body: JSON.stringify({ username, password, role }),
  }),
  updateUser: (id: number, update: Partial<Pick<User, 'role' | 'active'>>) => apiRequest<User>(`/api/admin/users/${id}`, {
    method: 'PATCH', body: JSON.stringify(update),
  }),
  exchanges: () => apiRequest<ExchangeCredential[]>('/api/settings/exchanges'),
  exchangeCatalogue: () => apiRequest<ExchangeCatalogueItem[]>('/api/settings/exchange-catalogue'),
  saveExchange: (exchange: ExchangeId, environment: string, credentials: Record<string, string>) => apiRequest<{ ok: boolean }>(`/api/settings/exchanges/${encodeURIComponent(exchange)}`, {
    method: 'PUT', body: JSON.stringify({ environment, credentials }),
  }),
  verifyExchange: (exchange: ExchangeId) => apiRequest<{ verified: boolean; message: string }>(`/api/settings/exchanges/${encodeURIComponent(exchange)}/verify`, { method: 'POST' }),
  exchangeBalances: (exchange: ExchangeId) => apiRequest<ExchangeBalances>(`/api/settings/exchanges/${encodeURIComponent(exchange)}/balances`),
  deleteExchange: (exchange: ExchangeId) => apiRequest<{ ok: boolean }>(`/api/settings/exchanges/${encodeURIComponent(exchange)}`, { method: 'DELETE' }),
}
