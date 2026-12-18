import axios from 'axios'

// A plataforma tem uma API unica; em desenvolvimento o Vite encaminha /api para o backend.
export const api = axios.create({ baseURL: '/api/v1' })
