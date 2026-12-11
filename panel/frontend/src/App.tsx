import { HashRouter, Navigate, Route, Routes } from 'react-router-dom';
import { TooltipProvider } from '@/components/ui';
import { Toaster } from '@/components/ui';
import { ThemeProvider } from '@/components/theme-provider';
import { PanelProvider } from '@/components/panel-provider';
import { AppUIProvider } from '@/components/app-ui';
import { AppShell } from '@/components/app-shell';
import { GlobalShortcuts } from '@/components/global-shortcuts';
import { LogDrawer } from '@/components/log-drawer';
import { ProjectsPage } from '@/pages/projects-page';
import { ActivityPage } from '@/pages/activity-page';
import { LogsPage } from '@/pages/logs-page';
import BuildSettingsPage from '@/pages/build-settings-page';
import AiSettingsPage from '@/pages/ai-settings-page';
import KeysPage from '@/pages/keys-page';

export default function App() {
  return (
    <ThemeProvider>
      <HashRouter>
        <PanelProvider>
          <AppUIProvider>
            <TooltipProvider delayDuration={200}>
              <GlobalShortcuts />
              <Routes>
                <Route element={<AppShell />}>
                  <Route index element={<Navigate to="/projects" replace />} />
                  <Route path="/projects" element={<ProjectsPage />} />
                  <Route path="/activity" element={<ActivityPage />} />
                  <Route path="/logs" element={<LogsPage />} />
                  <Route path="/settings/build" element={<BuildSettingsPage />} />
                  <Route path="/settings/ai" element={<AiSettingsPage />} />
                  <Route path="/settings/keys" element={<KeysPage />} />
                  <Route path="*" element={<Navigate to="/projects" replace />} />
                </Route>
              </Routes>
              <LogDrawer />
              <Toaster position="top-right" />
            </TooltipProvider>
          </AppUIProvider>
        </PanelProvider>
      </HashRouter>
    </ThemeProvider>
  );
}
