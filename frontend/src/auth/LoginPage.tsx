import { useState, type FormEvent } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Alert, Box, Button, Paper, Stack, TextField, Typography } from '@mui/material'
import { api, errorText, unwrap } from '@/api/client'
import { setToken } from './token'

export function LoginPage() {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const login = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/auth/login', {
          body: { username, password, scope: '' },
          headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
          // Já como texto: o Request do Node 22 (testes, sob jsdom) recusa o URLSearchParams de outro ambiente.
          bodySerializer: (body) =>
            new URLSearchParams({ username: body.username, password: body.password }).toString(),
        }),
      ),
    onSuccess: (token) => setToken(token.access_token),
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    login.mutate()
  }

  return (
    <Box component="main" sx={{ minHeight: '100%', display: 'grid', placeItems: 'center', p: 2 }}>
      <Paper variant="outlined" sx={{ p: 4, width: '100%', maxWidth: 380 }}>
        <Stack component="form" spacing={2.5} onSubmit={submit}>
          <div>
            <Typography component="h1" variant="h5">
              Network Intelligence
            </Typography>
            <Typography color="text.secondary">Monitoramento de rede 5G</Typography>
          </div>
          {login.isError && <Alert severity="error">{errorText(login.error)}</Alert>}
          <TextField
            label="Usuário"
            autoComplete="username"
            autoFocus
            required
            value={username}
            onChange={(event) => setUsername(event.target.value)}
          />
          <TextField
            label="Senha"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
          <Button type="submit" variant="contained" size="large" disabled={login.isPending}>
            {login.isPending ? 'Entrando…' : 'Entrar'}
          </Button>
        </Stack>
      </Paper>
    </Box>
  )
}
