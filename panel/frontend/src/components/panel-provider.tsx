import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { toast } from 'sonner';
import {
  ApiError,
  cancelJob,
  checkHealth,
  deleteKey,
  deleteProject,
  generateKey,
  loadBuild,
  loadConfig,
  loadHistory,
  loadKeys,
  openJobStream,
  probeBuild,
  pruneNow,
  refreshStatus,
  runAction,
  saveBuild,
  saveKey,
  saveProject as apiSaveProject,
  saveRetention,
  setToken,
  testKey,
} from '@/lib/api';
import { DEFAULT_BUILD_SETTINGS, HEALTH_REFRESH_MS, REFRESH_INTERVAL_MS, STORAGE_KEYS } from '@/lib/constants';
import type {
  BuildProbe,
  BuildSettings,
  BuildSettingsInput,
  GenerateKeyInput,
  HistoryQuery,
  HistoryRecord,
  JobState,
  KeysResponse,
  PanelConfig,
  Project,
  ProjectAction,
  ProjectHealth,
  ProjectInput,
  ProjectStatus,
  PruneResult,
  RetentionSettings,
  SSHKey,
  SSHKeyInput,
  TestKeyResponse,
} from '@/lib/types';

type JobView = {
  id: string;
  projectId: string;
  action: ProjectAction;
  state: JobState;
  startedAt: number;
};

export type LogSession = {
  jobId: string;
  projectId: string;
  projectName: string;
  action: ProjectAction;
  state: JobState;
  startedAt: number;
  lines: string[];
};

type PanelContextValue = {
  config: PanelConfig;
  projects: Project[];
  statuses: Record<string, ProjectStatus>;
  health: Record<string, ProjectHealth>;
  jobs: Record<string, JobView>;
  history: HistoryRecord[];
  historyCounts: Record<string, number>;
  historyTotal: number;
  keys: SSHKey[];
  sshDir: string;
  build: BuildSettings;
  loading: boolean;
  refreshing: boolean;
  error: string;
  lastUpdated: Date | null;
  logSession: LogSession | null;
  refreshAll: () => Promise<void>;
  refreshProject: (projectId: string, options?: { fresh?: boolean }) => Promise<void>;
  refreshHealth: (projectId: string, options?: { fresh?: boolean; attempts?: number }) => Promise<ProjectHealth>;
  loadProjectHistory: (projectId: string) => Promise<HistoryRecord[]>;
  saveProject: (project: ProjectInput) => Promise<Project>;
  removeProject: (projectId: string) => Promise<void>;
  runProjectAction: (project: Project, action: ProjectAction, target?: string) => Promise<void>;
  saveBuildSettings: (settings: BuildSettingsInput) => Promise<BuildSettings>;
  probeBuildSettings: (settings?: BuildSettingsInput) => Promise<BuildProbe>;
  /** 记录保留（作业日志 / 历史 / 构建包），只传要改的字段。 */
  saveRetentionSettings: (settings: Partial<RetentionSettings>) => Promise<RetentionSettings>;
  /** 立即清理一次过期记录，返回清理统计。 */
  pruneRecords: () => Promise<PruneResult>;
  saveSSHKey: (key: SSHKeyInput) => Promise<SSHKey>;
  removeSSHKey: (keyId: string) => Promise<void>;
  testSSHKey: (keyId: string, host?: string) => Promise<TestKeyResponse>;
  generateSSHKey: (input: GenerateKeyInput) => Promise<SSHKey>;
  reloadKeys: () => Promise<void>;
  closeLog: () => void;
  clearLog: () => void;
  cancelActiveJob: () => Promise<void>;
  projectOrder: string[];
  moveProject: (projectId: string, direction: -1 | 1) => void;
  reorderProject: (sourceId: string, targetId: string) => void;
};

const emptyConfig: PanelConfig = {
  defaults: {
    ssh_user: 'deployer',
    ssh_port: 22,
    ssh_key: '',
    remote_base: '/opt/apps',
    deploy_user: 'deployer',
    keep_releases: 5,
    health_retries: 30,
    health_interval: 2,
  },
  build: { ...DEFAULT_BUILD_SETTINGS },
  projects: [],
  actions: {
    deploy: '发布',
    dryrun: '演练',
    package: '仅打包',
    rollback: '回滚',
    restart: '执行脚本',
    history: '服务器备份',
    diag: '性能诊断',
  },
};

const PanelContext = createContext<PanelContextValue | null>(null);

function readOrder(projects: Project[]) {
  const ids = projects.map((project) => project.id);
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEYS.cardOrder) || '[]');
    if (!Array.isArray(saved)) return ids;
    const order = saved.filter((id): id is string => typeof id === 'string' && ids.includes(id));
    ids.forEach((id) => { if (!order.includes(id)) order.push(id); });
    return order;
  } catch (_) {
    return ids;
  }
}

function persistOrder(order: string[]) {
  try { localStorage.setItem(STORAGE_KEYS.cardOrder, JSON.stringify(order)); } catch (_) {}
}

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : String(error);
}

export function PanelProvider({ children }: { children: ReactNode }) {
  const [config, setConfig] = useState<PanelConfig>(emptyConfig);
  const [statuses, setStatuses] = useState<Record<string, ProjectStatus>>({});
  const [health, setHealth] = useState<Record<string, ProjectHealth>>({});
  const [jobs, setJobs] = useState<Record<string, JobView>>({});
  const [history, setHistory] = useState<HistoryRecord[]>([]);
  const [historyCounts, setHistoryCounts] = useState<Record<string, number>>({});
  const [historyTotal, setHistoryTotal] = useState(0);
  const [keys, setKeys] = useState<SSHKey[]>([]);
  const [sshDir, setSshDir] = useState('');
  const [build, setBuild] = useState<BuildSettings>({ ...DEFAULT_BUILD_SETTINGS });
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [logSession, setLogSession] = useState<LogSession | null>(null);
  const [projectOrder, setProjectOrder] = useState<string[]>([]);
  const streamRef = useRef<EventSource | null>(null);
  const logRef = useRef<LogSession | null>(null);
  const refreshRef = useRef<() => Promise<void>>(async () => {});
  // 健康结果的本地缓存（state 的镜像 + 抓到的时间），用来压住轮询频率
  const healthRef = useRef<Record<string, ProjectHealth>>({});
  const healthFetchedAtRef = useRef<Record<string, number>>({});

  const applyKeys = useCallback((response: KeysResponse) => {
    setKeys(response.items || []);
    setSshDir(response.ssh_dir || '');
  }, []);

  const reloadKeys = useCallback(async () => {
    applyKeys(await loadKeys());
  }, [applyKeys]);

  const refreshHistory = useCallback(async () => {
    const response = await loadHistory({ limit: 100 });
    setHistory(response.items || []);
    setHistoryCounts(response.counts || {});
    setHistoryTotal(response.total || response.items?.length || 0);
  }, []);

  const refreshHealth = useCallback(async (
    projectId: string,
    options: { fresh?: boolean; attempts?: number } = {},
  ): Promise<ProjectHealth> => {
    // 健康探测每次都要再开一条 SSH；页面每 30s 轮询一次，全都探会把
    // 服务器和面板都拖慢。所以非强制刷新时，60s 内直接复用上一次结果。
    const cached = healthRef.current[projectId];
    const fetchedAt = healthFetchedAtRef.current[projectId] || 0;
    if (!options.fresh && cached && Date.now() - fetchedAt < HEALTH_REFRESH_MS) {
      return cached;
    }
    try {
      const result = await checkHealth(projectId, options);
      healthRef.current = { ...healthRef.current, [projectId]: result };
      healthFetchedAtRef.current = { ...healthFetchedAtRef.current, [projectId]: Date.now() };
      setHealth((current) => ({ ...current, [projectId]: result }));
      return result;
    } catch (healthError) {
      const failed: ProjectHealth = {
        ok: false,
        state: 'error',
        method: 'http',
        detail: errorMessage(healthError),
      };
      healthFetchedAtRef.current = { ...healthFetchedAtRef.current, [projectId]: Date.now() };
      setHealth((current) => ({ ...current, [projectId]: failed }));
      return failed;
    }
  }, []);

  const refreshProject = useCallback(async (
    projectId: string,
    options: { fresh?: boolean } = {},
  ) => {
    // 状态和健康并行：两个都是每台服务器一条 SSH，串行会让刷新明显变慢。
    await Promise.all([
      (async () => {
        try {
          const status = await refreshStatus(projectId);
          setStatuses((current) => ({ ...current, [projectId]: status }));
        } catch (refreshError) {
          setStatuses((current) => ({
            ...current,
            [projectId]: { ok: false, error: errorMessage(refreshError) },
          }));
        }
      })(),
      refreshHealth(projectId, options),
    ]);
  }, [refreshHealth]);

  const refreshAll = useCallback(async () => {
    setRefreshing(true);
    try {
      const currentConfig = config.projects.length ? config : await loadConfig();
      if (!config.projects.length) setConfig(currentConfig);
      await Promise.all((currentConfig.projects || []).map((project) => refreshProject(project.id)));
      await refreshHistory();
      setLastUpdated(new Date());
      setError('');
    } catch (refreshError) {
      const message = errorMessage(refreshError);
      setError(message);
      if (refreshError instanceof ApiError && refreshError.status === 401) {
        const token = window.prompt('请输入面板访问令牌（server.token）');
        if (token !== null) {
          setToken(token);
          window.location.reload();
          return;
        }
      }
      toast.error('刷新失败：' + message);
    } finally {
      setRefreshing(false);
    }
  }, [config, refreshHistory, refreshProject]);

  refreshRef.current = refreshAll;

  useEffect(() => {
    let cancelled = false;
    async function bootstrap() {
      setLoading(true);
      try {
        const [nextConfig, nextHistory, nextKeys, nextBuild] = await Promise.all([
          loadConfig(),
          loadHistory({ limit: 100 }),
          loadKeys(),
          loadBuild(),
        ]);
        if (cancelled) return;
        setConfig(nextConfig);
        // 后端会在 /api/config 里带上最近一次探测结果，首屏先显示它，
        // 紧接着的 refreshProject 再用一次新探测覆盖（避免卡片先闪一下"未配置"）。
        const seededHealth: Record<string, ProjectHealth> = {};
        (nextConfig.projects || []).forEach((project) => {
          if (project.last_health) seededHealth[project.id] = project.last_health;
        });
        setHealth(seededHealth);
        setBuild(nextBuild.settings || nextConfig.build || { ...DEFAULT_BUILD_SETTINGS });
        setHistory(nextHistory.items || []);
        setHistoryCounts(nextHistory.counts || {});
        setHistoryTotal(nextHistory.total || nextHistory.items?.length || 0);
        applyKeys(nextKeys);
        setProjectOrder(readOrder(nextConfig.projects || []));
        // 页面先用配置文件 + 上次的探测结果渲染；状态/健康探测要走 SSH，
        // 慢的时候能把首屏拖十几秒，放后台补（卡片会自己从"查询中"变成结果）。
        setLoading(false);
        void Promise.all((nextConfig.projects || []).map((project) => refreshProject(project.id)))
          .then(() => { if (!cancelled) setLastUpdated(new Date()); })
          .catch(() => {});
      } catch (bootstrapError) {
        if (cancelled) return;
        const message = errorMessage(bootstrapError);
        setError(message);
        if (bootstrapError instanceof ApiError && bootstrapError.status === 401) {
          const token = window.prompt('请输入面板访问令牌（server.token）');
          if (token !== null) {
            setToken(token);
            window.location.reload();
            return;
          }
        }
        toast.error('加载面板失败：' + message);
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void bootstrap();
    return () => { cancelled = true; };
  }, [applyKeys, refreshProject]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      if (!document.hidden) void refreshRef.current();
    }, REFRESH_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => () => {
    streamRef.current?.close();
  }, []);

  const projects = useMemo(() => {
    const order = projectOrder.length ? projectOrder : readOrder(config.projects || []);
    return [...(config.projects || [])].sort(
      (a, b) => order.indexOf(a.id) - order.indexOf(b.id),
    );
  }, [config.projects, projectOrder]);

  const moveProject = useCallback((projectId: string, direction: -1 | 1) => {
    setProjectOrder((current) => {
      const order = current.length ? [...current] : readOrder(config.projects || []);
      const from = order.indexOf(projectId);
      if (from < 0) return current;
      const to = Math.max(0, Math.min(order.length - 1, from + direction));
      if (from === to) return current;
      order.splice(from, 1);
      order.splice(to, 0, projectId);
      persistOrder(order);
      return order;
    });
  }, [config.projects]);

  const reorderProject = useCallback((sourceId: string, targetId: string) => {
    setProjectOrder((current) => {
      const order = current.length ? [...current] : readOrder(config.projects || []);
      const from = order.indexOf(sourceId);
      const target = order.indexOf(targetId);
      if (from < 0 || target < 0 || from === target) return current;
      order.splice(from, 1);
      order.splice(target, 0, sourceId);
      persistOrder(order);
      return order;
    });
  }, [config.projects]);

  const loadProjectHistory = useCallback(async (projectId: string) => {
    const response = await loadHistory({ project: projectId, limit: 200 });
    return response.items || [];
  }, []);

  const saveProject = useCallback(async (project: ProjectInput) => {
    const response = await apiSaveProject(project);
    const nextConfig = await loadConfig();
    setConfig(nextConfig);
    setProjectOrder(readOrder(nextConfig.projects || []));
    // 状态/健康探测要走 SSH 到目标机，慢的时候能拖十几秒；保存成功不该等它们。
    // 后台刷新，卡片照常自己更新。
    void refreshProject(response.project.id, { fresh: true });
    void refreshHistory().catch(() => {});
    return response.project;
  }, [refreshHistory, refreshProject]);

  const removeProject = useCallback(async (projectId: string) => {
    await deleteProject(projectId);
    const nextConfig = await loadConfig();
    setConfig(nextConfig);
    setProjectOrder(readOrder(nextConfig.projects || []));
    setStatuses((current) => {
      const next = { ...current };
      delete next[projectId];
      return next;
    });
    setHealth((current) => {
      const next = { ...current };
      delete next[projectId];
      return next;
    });
    delete healthRef.current[projectId];
    delete healthFetchedAtRef.current[projectId];
    await refreshHistory();
  }, [refreshHistory]);

  const closeLog = useCallback(() => {
    streamRef.current?.close();
    streamRef.current = null;
    logRef.current = null;
    setLogSession(null);
  }, []);

  const runProjectAction = useCallback(async (project: Project, action: ProjectAction, target = '') => {
    try {
      const response = await runAction(project.id, action, { target });
      const startedAt = Date.now();
      const job: JobView = { id: response.job, projectId: project.id, action, state: 'running', startedAt };
      setJobs((current) => ({ ...current, [project.id]: job }));
      const session: LogSession = {
        jobId: response.job,
        projectId: project.id,
        projectName: project.name || project.id,
        action,
        state: 'running',
        startedAt,
        lines: [],
      };
      streamRef.current?.close();
      logRef.current = session;
      setLogSession(session);
      const stream = openJobStream(response.job, {
        onLine: (line) => {
          setLogSession((current) => current && current.jobId === response.job
            ? { ...current, lines: [...current.lines, line] }
            : current);
        },
        onDone: (event) => {
          setJobs((current) => ({
            ...current,
            [project.id]: { ...job, state: event.state },
          }));
          setLogSession((current) => current && current.jobId === response.job
            ? { ...current, state: event.state, lines: [...current.lines, event.state === 'success' ? '✓ 完成' : event.state === 'canceled' ? '■ 已取消' : '✗ 失败'] }
            : current);
          stream.close();
          if (streamRef.current === stream) streamRef.current = null;
          window.setTimeout(async () => {
            // 发布/回滚/重启结束后要重新探健康：门禁失败时这里能立刻看到"不健康"。
            await refreshProject(project.id, { fresh: true });
            await refreshHistory();
          }, 700);
        },
        onError: () => {
          // EventSource reports a normal close as an error too; final state is
          // authoritative when the named done event arrives.
        },
      });
      streamRef.current = stream;
    } catch (actionError) {
      toast.error(errorMessage(actionError));
    }
  }, [refreshHistory, refreshProject]);

  const saveBuildSettings = useCallback(async (settings: BuildSettingsInput) => {
    const response = await saveBuild(settings);
    setBuild(response.build);
    setConfig((current) => ({ ...current, build: response.build }));
    return response.build;
  }, []);

  const probeBuildSettings = useCallback(async (settings?: BuildSettingsInput) => {
    const response = await probeBuild(settings);
    if (response.settings) {
      setBuild(response.settings);
      setConfig((current) => ({ ...current, build: response.settings }));
    }
    return response;
  }, []);

  const saveRetentionSettings = useCallback(async (settings: Partial<RetentionSettings>) => {
    const response = await saveRetention(settings);
    setConfig((current) => ({ ...current, retention: response.retention }));
    return response.retention;
  }, []);

  const pruneRecords = useCallback(async () => {
    const response = await pruneNow();
    return response.pruned;
  }, []);

  const saveSSHKey = useCallback(async (key: SSHKeyInput) => {
    const response = await saveKey(key);
    await reloadKeys();
    return response.key;
  }, [reloadKeys]);

  const removeSSHKey = useCallback(async (keyId: string) => {
    await deleteKey(keyId);
    await reloadKeys();
  }, [reloadKeys]);

  const testSSHKey = useCallback(async (keyId: string, host?: string) => {
    const response = await testKey(keyId, host);
    await reloadKeys();
    return response;
  }, [reloadKeys]);

  const generateSSHKey = useCallback(async (input: GenerateKeyInput) => {
    const response = await generateKey(input);
    await reloadKeys();
    return response.key;
  }, [reloadKeys]);

  const clearLog = useCallback(() => {
    setLogSession((current) => current ? { ...current, lines: [] } : current);
  }, []);

  const cancelActiveJob = useCallback(async () => {
    if (!logRef.current) return;
    await cancelJob(logRef.current.jobId);
    toast.success('已请求中止');
  }, []);

  const value = useMemo<PanelContextValue>(() => ({
    config,
    projects,
    statuses,
    health,
    jobs,
    history,
    historyCounts,
    historyTotal,
    keys,
    sshDir,
    build,
    loading,
    refreshing,
    error,
    lastUpdated,
    logSession,
    refreshAll,
    refreshProject,
    refreshHealth,
    loadProjectHistory,
    saveProject,
    removeProject,
    runProjectAction,
    saveBuildSettings,
    probeBuildSettings,
    saveRetentionSettings,
    pruneRecords,
    saveSSHKey,
    removeSSHKey,
    testSSHKey,
    generateSSHKey,
    reloadKeys,
    closeLog,
    clearLog,
    cancelActiveJob,
    projectOrder,
    moveProject,
    reorderProject,
  }), [
    config, projects, statuses, health, jobs, history, historyCounts, historyTotal, keys, sshDir,
    build, loading, refreshing, error, lastUpdated, logSession, refreshAll, refreshProject,
    refreshHealth, loadProjectHistory, saveProject, removeProject, runProjectAction, saveBuildSettings,
    probeBuildSettings, saveRetentionSettings, pruneRecords, saveSSHKey, removeSSHKey, testSSHKey,
    generateSSHKey, reloadKeys,
    closeLog, clearLog, cancelActiveJob, projectOrder, moveProject, reorderProject,
  ]);

  return <PanelContext.Provider value={value}>{children}</PanelContext.Provider>;
}

export function usePanel() {
  const context = useContext(PanelContext);
  if (!context) throw new Error('usePanel must be used within PanelProvider');
  return context;
}
