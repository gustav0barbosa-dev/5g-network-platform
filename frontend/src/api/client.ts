import axios from 'axios'

export const networkApi = axios.create({ baseURL: '/api/network' })
export const alertsApi = axios.create({ baseURL: '/api/alerts' })
export const usersApi = axios.create({ baseURL: '/api/users' })
export const analyticsApi = axios.create({ baseURL: '/api/analytics' })

// Interceptor de auth (JWT) a ser conectado ao user-service futuramente
;[networkApi, alertsApi, usersApi, analyticsApi].forEach((client) => {
  client.interceptors.request.use((config) => {
    const token = localStorage.getItem('access_token')
    if (token) {
      config.headers.Authorization = `Bearer ${token}`
    }
    return config
  })
})
