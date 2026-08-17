import { Routes, Route } from 'react-router-dom'

// Páginas serão implementadas em src/pages/*
// import LoginPage from '@/pages/Login'
// import DashboardPage from '@/pages/Dashboard'
// import NetworkPage from '@/pages/Network'
// import AlertsPage from '@/pages/Alerts'
// import AnalyticsPage from '@/pages/Analytics'
// import SettingsPage from '@/pages/Settings'

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<div>5G Network Intelligence Platform — em construção</div>} />
      {/*
      <Route path="/login" element={<LoginPage />} />
      <Route path="/dashboard" element={<DashboardPage />} />
      <Route path="/network" element={<NetworkPage />} />
      <Route path="/alerts" element={<AlertsPage />} />
      <Route path="/analytics" element={<AnalyticsPage />} />
      <Route path="/settings" element={<SettingsPage />} />
      */}
    </Routes>
  )
}
