import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import type { HistoryRecord, Project } from '@/lib/types';
import { ProjectDialog } from '@/components/dialogs/project-dialog';
import { RollbackDialog } from '@/components/dialogs/rollback-dialog';
import { HistoryDialog } from '@/components/dialogs/history-dialog';
import { BuildDetailDialog } from '@/components/dialogs/build-detail-dialog';
import { DiagnoseDialog } from '@/components/dialogs/diagnose-dialog';
import { CommandPalette } from '@/components/command-palette';

type AppUIContextValue = {
  openProject: (project?: Project | null) => void;
  openHistory: (project: Project) => void;
  openDetail: (record: HistoryRecord) => void;
  openRollback: (project: Project) => void;
  /**
   * 性能诊断是项目级操作，但从哪里发起不该受限：卡片、列表行、命令面板
   * 都调同一个入口，弹窗本身只在这一个 Provider 里挂一次。
   */
  openDiagnose: (project: Project) => void;
  openCommandPalette: () => void;
  closeCommandPalette: () => void;
};

const AppUIContext = createContext<AppUIContextValue | null>(null);

export function AppUIProvider({ children }: { children: ReactNode }) {
  const [projectDialog, setProjectDialog] = useState<Project | null | undefined>(undefined);
  const [historyProject, setHistoryProject] = useState<Project | null>(null);
  const [detailRecord, setDetailRecord] = useState<HistoryRecord | null>(null);
  const [rollbackProject, setRollbackProject] = useState<Project | null>(null);
  const [diagnoseProject, setDiagnoseProject] = useState<Project | null>(null);
  const [commandOpen, setCommandOpen] = useState(false);

  const openProject = useCallback((project?: Project | null) => setProjectDialog(project ?? null), []);
  const openHistory = useCallback((project: Project) => setHistoryProject(project), []);
  const openDetail = useCallback((record: HistoryRecord) => setDetailRecord(record), []);
  const openRollback = useCallback((project: Project) => setRollbackProject(project), []);
  const openDiagnose = useCallback((project: Project) => setDiagnoseProject(project), []);
  const openCommandPalette = useCallback(() => setCommandOpen(true), []);
  const closeCommandPalette = useCallback(() => setCommandOpen(false), []);

  const value = useMemo<AppUIContextValue>(() => ({
    openProject,
    openHistory,
    openDetail,
    openRollback,
    openDiagnose,
    openCommandPalette,
    closeCommandPalette,
  }), [openProject, openHistory, openDetail, openRollback, openDiagnose, openCommandPalette, closeCommandPalette]);

  return (
    <AppUIContext.Provider value={value}>
      {children}
      <ProjectDialog
        project={projectDialog === undefined ? undefined : projectDialog}
        open={projectDialog !== undefined}
        onOpenChange={(open) => { if (!open) setProjectDialog(undefined); }}
      />
      <RollbackDialog project={rollbackProject} onOpenChange={(open) => { if (!open) setRollbackProject(null); }} />
      <HistoryDialog project={historyProject} onOpenChange={(open) => { if (!open) setHistoryProject(null); }} />
      <BuildDetailDialog record={detailRecord} onOpenChange={(open) => { if (!open) setDetailRecord(null); }} />
      <DiagnoseDialog project={diagnoseProject} open={Boolean(diagnoseProject)} onOpenChange={(open) => { if (!open) setDiagnoseProject(null); }} />
      <CommandPalette open={commandOpen} onOpenChange={setCommandOpen} />
    </AppUIContext.Provider>
  );
}

export function useAppUI() {
  const context = useContext(AppUIContext);
  if (!context) throw new Error('useAppUI must be used within AppUIProvider');
  return context;
}
