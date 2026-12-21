import type { PaletteMode } from '@mui/material'
import { createTheme, type Theme } from '@mui/material/styles'
import type { Severity } from '@/api/types'

/** Cores dos gráficos. A ordem das séries é a que garante a distinção por quem não vê todas as cores. */
export interface ChartColors {
  series: string[]
  band: string
  grid: string
  axis: string
  text: string
  surface: string
}

const CHART: Record<PaletteMode, ChartColors> = {
  light: {
    series: ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac'],
    band: '#8a8a8a',
    grid: '#e7e7e7',
    axis: '#c2c2c2',
    text: '#666666',
    surface: '#ffffff',
  },
  dark: {
    series: ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b'],
    band: '#9c9c9c',
    grid: '#303030',
    axis: '#474747',
    text: '#9c9c9c',
    surface: '#191919',
  },
}

export const chartColors = (theme: Theme): ChartColors => CHART[theme.palette.mode]

/** Cor de estado: sempre ao lado do nome da severidade, nunca sozinha. */
export const SEVERITY_COLOR: Record<Severity, string> = {
  CRITICAL: '#dc3c3d',
  HIGH: '#f18a59',
  MEDIUM: '#fbb315',
  LOW: '#8a8a8a',
}

export function makeTheme(mode: PaletteMode): Theme {
  const light = mode === 'light'
  return createTheme({
    palette: {
      mode,
      primary: { main: light ? '#1b64be' : '#6aabf1' },
      background: { default: light ? '#f7f7f8' : '#0b0b0b', paper: light ? '#ffffff' : '#191919' },
      text: { primary: light ? '#191919' : '#efefef', secondary: light ? '#5c5c5c' : '#a8a8a8' },
    },
    shape: { borderRadius: 8 },
    typography: {
      fontFamily: 'system-ui, -apple-system, "Segoe UI", sans-serif',
      h5: { fontWeight: 600, letterSpacing: '-0.01em' },
      h6: { fontWeight: 600, fontSize: '1rem' },
      button: { textTransform: 'none', fontWeight: 600 },
    },
    components: {
      MuiButton: { defaultProps: { disableElevation: true } },
      MuiTextField: { defaultProps: { size: 'small' } },
      MuiTableCell: { styleOverrides: { head: { fontWeight: 600 } } },
    },
  })
}
