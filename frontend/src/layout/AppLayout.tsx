import { Suspense, useState } from 'react'
import { NavLink, Outlet, useNavigate } from 'react-router-dom'
import {
  AppBar,
  Box,
  Button,
  Chip,
  Drawer,
  IconButton,
  Link,
  List,
  ListItem,
  ListItemButton,
  ListItemIcon,
  ListItemText,
  MenuItem,
  Snackbar,
  TextField,
  Toolbar,
  Tooltip,
  Typography,
  useMediaQuery,
  type Theme,
} from '@mui/material'
import DarkModeIcon from '@mui/icons-material/DarkModeOutlined'
import DashboardIcon from '@mui/icons-material/SpaceDashboardOutlined'
import IncidentIcon from '@mui/icons-material/AssignmentLateOutlined'
import LightModeIcon from '@mui/icons-material/LightModeOutlined'
import LogoutIcon from '@mui/icons-material/Logout'
import MenuIcon from '@mui/icons-material/Menu'
import MonitoringIcon from '@mui/icons-material/CellTowerOutlined'
import RiskIcon from '@mui/icons-material/SpeedOutlined'
import AnomalyIcon from '@mui/icons-material/TroubleshootOutlined'
import { useAnalysis } from '@/analysis/AnalysisContext'
import { useLive } from '@/api/live'
import type { Classification } from '@/api/types'
import { logout, useUser } from '@/auth/AuthProvider'
import { CLASSIFICATION, formatDateTime } from '@/format'
import { Loading, QueryError } from '@/ui/QueryState'

const WIDTH = 232
const PAGES = [
  { path: '/', label: 'Visão geral', icon: <DashboardIcon /> },
  { path: '/monitoramento', label: 'Monitoramento', icon: <MonitoringIcon /> },
  { path: '/anomalias', label: 'Anomalias', icon: <AnomalyIcon /> },
  { path: '/risco', label: 'Risco', icon: <RiskIcon /> },
  { path: '/incidentes', label: 'Incidentes', icon: <IncidentIcon /> },
]

export function AppLayout({ dark, onToggleDark }: { dark: boolean; onToggleDark: () => void }) {
  const wide = useMediaQuery((theme: Theme) => theme.breakpoints.up('md'))
  const [open, setOpen] = useState(false)
  const user = useUser()
  const { connected } = useLive()
  const selection = useAnalysis()

  return (
    <Box sx={{ display: 'flex', minHeight: '100%' }}>
      <Link
        href="#conteudo"
        sx={{ position: 'absolute', left: -9999, zIndex: 2000, p: 1, bgcolor: 'background.paper', '&:focus': { left: 8, top: 8 } }}
      >
        Pular para o conteúdo
      </Link>
      <Drawer
        variant={wide ? 'permanent' : 'temporary'}
        open={wide || open}
        onClose={() => setOpen(false)}
        sx={{ width: wide ? WIDTH : 0, flexShrink: 0, '& .MuiDrawer-paper': { width: WIDTH } }}
      >
        <Box sx={{ px: 2.5, py: 2.25 }}>
          <Typography fontWeight={700}>Network Intelligence</Typography>
          <Typography variant="body2" color="text.secondary">
            Rede 5G simulada
          </Typography>
        </Box>
        <List component="nav" aria-label="Principal" sx={{ px: 1 }}>
          {PAGES.map((page) => (
            <ListItem key={page.path} disablePadding component="div">
              <ListItemButton
                component={NavLink}
                to={page.path}
                end={page.path === '/'}
                onClick={() => setOpen(false)}
                sx={{ borderRadius: 1, '&.active': { bgcolor: 'action.selected', color: 'primary.main' } }}
              >
                <ListItemIcon sx={{ minWidth: 38, color: 'inherit' }}>{page.icon}</ListItemIcon>
                <ListItemText primary={page.label} />
              </ListItemButton>
            </ListItem>
          ))}
        </List>
      </Drawer>

      <Box sx={{ flex: 1, minWidth: 0 }}>
        <AppBar position="sticky" color="inherit" elevation={0} sx={{ borderBottom: 1, borderColor: 'divider' }}>
          <Toolbar sx={{ gap: 1.5, flexWrap: 'wrap', py: 1 }}>
            {!wide && (
              <IconButton aria-label="Abrir menu" edge="start" onClick={() => setOpen(true)}>
                <MenuIcon />
              </IconButton>
            )}
            <AnalysisSelect />
            <Box sx={{ flex: 1 }} />
            <Tooltip title={connected ? 'Alertas e incidentes chegam na hora' : 'Sem eventos ao vivo: atualiza a cada 5 segundos'}>
              <Chip
                size="small"
                variant="outlined"
                color={connected ? 'success' : 'default'}
                label={connected ? 'Ao vivo' : 'Reconectando'}
              />
            </Tooltip>
            <IconButton aria-label={dark ? 'Usar tema claro' : 'Usar tema escuro'} onClick={onToggleDark}>
              {dark ? <LightModeIcon /> : <DarkModeIcon />}
            </IconButton>
            <Typography variant="body2" color="text.secondary">
              {user.username} · {user.role === 'operator' ? 'operador' : 'leitura'}
            </Typography>
            <IconButton aria-label="Sair" onClick={logout}>
              <LogoutIcon />
            </IconButton>
          </Toolbar>
        </AppBar>
        <Box component="main" id="conteudo" tabIndex={-1} sx={{ p: { xs: 2, md: 3 }, maxWidth: 1440, mx: 'auto', outline: 'none' }}>
          {selection.error ? (
            <QueryError error={selection.error} onRetry={selection.retry} />
          ) : selection.loading ? (
            <Loading />
          ) : (
            <Suspense fallback={<Loading />}>
              <Outlet />
            </Suspense>
          )}
        </Box>
      </Box>
      <IncidentToast />
    </Box>
  )
}

function AnalysisSelect() {
  const { analyses, choice, choose } = useAnalysis()
  return (
    <TextField
      select
      label="Análise"
      value={choice}
      onChange={(event) => choose(event.target.value)}
      sx={{ minWidth: 260, maxWidth: 380 }}
    >
      <MenuItem value="latest">Mais recente</MenuItem>
      {analyses.map((item) => (
        <MenuItem key={item.id} value={item.id}>
          {formatDateTime(item.started_at)} · {item.mode === 'stream' ? 'contínua' : 'em lote'} · {item.incidents} incid.
        </MenuItem>
      ))}
    </TextField>
  )
}

function IncidentToast() {
  const { notice, dismiss } = useLive()
  const navigate = useNavigate()
  return (
    <Snackbar
      key={notice?.id}
      open={notice !== null}
      autoHideDuration={8000}
      onClose={(_, reason) => reason !== 'clickaway' && dismiss()}
      message={
        notice && `Novo incidente em ${notice.cell_code}: ${CLASSIFICATION[notice.classification as Classification]}`
      }
      action={
        <Button
          size="small"
          color="inherit"
          onClick={() => {
            navigate(`/incidentes/${notice?.id}`)
            dismiss()
          }}
        >
          Abrir
        </Button>
      }
    />
  )
}
