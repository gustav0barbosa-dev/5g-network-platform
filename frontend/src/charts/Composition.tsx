import { Box, Stack, Tooltip, Typography, useTheme } from '@mui/material'
import { COMPONENTS, COMPONENT_NAMES, formatNumber } from '@/format'
import { chartColors } from '@/theme'

/** Barra de 0 a 100 com os pontos de cada componente do score. */
export function CompositionBar({ points, label }: { points: Record<string, number>; label: string }) {
  const { series } = chartColors(useTheme())
  const text = COMPONENT_NAMES.map((name) => `${COMPONENTS[name]} ${formatNumber(points[name])}`).join(', ')
  return (
    <Box role="img" aria-label={`${label}: ${text}`} sx={{ display: 'flex', gap: '2px', height: 14, width: '100%' }}>
      {COMPONENT_NAMES.map((name, index) =>
        points[name] > 0 ? (
          <Tooltip key={name} describeChild title={`${COMPONENTS[name]}: ${formatNumber(points[name])} pontos`}>
            <Box sx={{ width: `${points[name]}%`, bgcolor: series[index], borderRadius: 0.5 }} />
          </Tooltip>
        ) : null,
      )}
    </Box>
  )
}

/** Legenda e, com `points`, também a lista dos valores: nada depende só da cor. */
export function CompositionLegend({ points }: { points?: Record<string, number> }) {
  const { series } = chartColors(useTheme())
  return (
    <Stack component="ul" direction={points ? 'column' : 'row'} flexWrap="wrap" columnGap={2} rowGap={0.5} sx={{ listStyle: 'none', p: 0, m: 0 }}>
      {COMPONENT_NAMES.map((name, index) => (
        <Typography key={name} component="li" variant="body2" sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
          <Box component="span" aria-hidden sx={{ width: 10, height: 10, bgcolor: series[index], borderRadius: 0.5 }} />
          <Box component="span" color="text.secondary" sx={{ flex: 1 }}>
            {COMPONENTS[name]}
          </Box>
          {points && <span>{formatNumber(points[name])}</span>}
        </Typography>
      ))}
    </Stack>
  )
}
