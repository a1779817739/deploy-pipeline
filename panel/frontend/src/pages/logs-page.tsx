import { useEffect, useMemo, useState } from 'react';
import { AlertTriangle, FileText, RefreshCw, Terminal } from 'lucide-react';
import { useSearchParams } from 'react-router-dom';
import { Badge, Button, Card, EmptyState, Input, Select, Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui';
import { usePanel } from '@/components/panel-provider';
import { LogHistoryPanel } from '@/components/log-history-panel';
import { LogViewer } from '@/components/log-viewer';
import { LogSearchDialog } from '@/components/dialogs/log-search-dialog';
import { ApiError, loadLogSources } from '@/lib/api';
import type { LogSource, LogSourcesResponse } from '@/lib/types';
import { cn } from '@/lib/utils';

const EMPTY_SOURCES: LogSourcesResponse = { current: [], history: [], errors: [] };

export function LogsPage() {
  const { projects, loading } = usePanel();
  const [searchParams, setSearchParams] = useSearchParams();
  /**
   * `?project=` / `?host=` 让「项目卡片 → 查看日志」直接定位到那个项目和那台主机；
   * 用户在页面里改选择时写回 URL，刷新或分享链接都还原到同一处，不会悄悄丢掉选择。
   */
  const requestedProject = searchParams.get('project') || '';
  const requestedHost = searchParams.get('host') || '';
  const [projectId, setProjectId] = useState(requestedProject);
  const [host, setHost] = useState(requestedHost || 'localhost');
  const [tab, setTab] = useState<'realtime' | 'history'>('realtime');
  const [sources, setSources] = useState<LogSourcesResponse>(EMPTY_SOURCES);
  const [sourcesLoading, setSourcesLoading] = useState(false);
  const [sourcesError, setSourcesError] = useState('');
  const [refreshKey, setRefreshKey] = useState(0);
  const [sourceId, setSourceId] = useState('');
  const [searchSource, setSearchSource] = useState<LogSource | null>(null);

  const project = useMemo(() => projects.find((item) => item.id === projectId) || null, [projects, projectId]);
  const hosts = useMemo(() => (project?.hosts?.length ? project.hosts : ['localhost']), [project]);
  // 切项目的一瞬间 host 可能还是上一个项目的值：先落到本项目第一台，避免拿错主机发请求
  const effectiveHost = useMemo(
    () => (hosts.includes(host) ? host : (hosts[0] || 'localhost')),
    [hosts, host],
  );

  // 首屏/项目删掉后，自动选一个可用项目；URL 里指定了有效项目时以 URL 为准
  useEffect(() => {
    if (projects.length === 0) {
      if (projectId) setProjectId('');
      return;
    }
    const fromUrl = requestedProject && projects.some((item) => item.id === requestedProject) ? requestedProject : '';
    if (fromUrl && fromUrl !== projectId) {
      setProjectId(fromUrl);
      if (requestedHost) setHost(requestedHost);
      return;
    }
    if (!projectId || !projects.some((item) => item.id === projectId)) {
      setProjectId(fromUrl || projects[0].id);
    }
  }, [projects, projectId, requestedProject, requestedHost]);

  // 选择变化写回 URL；用 replace 避免每次切换都塞一条历史记录
  useEffect(() => {
    if (!projectId) return;
    const params = new URLSearchParams(searchParams);
    const nextHost = hosts.includes(host) ? host : '';
    if (params.get('project') === projectId && (params.get('host') || '') === nextHost) return;
    params.set('project', projectId);
    if (nextHost) params.set('host', nextHost);
    else params.delete('host');
    setSearchParams(params, { replace: true });
  }, [projectId, host, hosts, searchParams, setSearchParams]);

  // 切项目时重置主机与日志源
  useEffect(() => {
    if (!project) return;
    // URL 明确指定了本项目的主机就沿用，否则落到第一台
    const fromUrl = requestedHost && (project.hosts || []).includes(requestedHost) ? requestedHost : '';
    setHost(fromUrl || project.hosts?.[0] || 'localhost');
    setSourceId('');
    setTab('realtime');
    setSearchSource(null);
  }, [project?.id]);

  // 列当前/历史日志源（首次走 30s 缓存，刷新按钮强制 fresh）
  useEffect(() => {
    if (!projectId) {
      setSources(EMPTY_SOURCES);
      return;
    }
    let cancelled = false;
    setSourcesLoading(true);
    setSourcesError('');
    loadLogSources(projectId, { host: effectiveHost, fresh: refreshKey > 0 })
      .then((data) => {
        if (cancelled) return;
        setSources(data);
        setSourceId((current) => (data.current.some((item) => item.id === current)
          ? current
          : (data.current[0]?.id || '')));
      })
      .catch((error) => {
        if (cancelled) return;
        setSources(EMPTY_SOURCES);
        const message = error instanceof Error ? error.message : String(error);
        setSourcesError(error instanceof ApiError && error.status === 404
          ? `日志接口不存在（${message}）：面板后端可能还是旧进程，请停止并重新启动 panel.py 后再刷新。`
          : message);
      })
      .finally(() => {
        if (!cancelled) setSourcesLoading(false);
      });
    return () => { cancelled = true; };
  }, [projectId, effectiveHost, refreshKey]);

  const currentSource = useMemo(
    () => sources.current.find((item) => item.id === sourceId) || sources.current[0] || null,
    [sources.current, sourceId],
  );

  if (loading) {
    return <div className="space-y-4">{[0, 1, 2].map((item) => <div key={item} className="h-24 animate-pulse rounded-xl border border-border bg-card" />)}</div>;
  }

  const noProjects = projects.length === 0;

  return (
    <div className="flex flex-col gap-5 lg:h-[calc(100dvh-8rem)] lg:min-h-0 lg:overflow-hidden">
      <div className="flex shrink-0 flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-foreground">实时日志</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            看每个服务自己配置的日志文件；实时页签滚动当前日志，历史页签看轮转归档。
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => setRefreshKey((value) => value + 1)}
          disabled={!projectId || sourcesLoading}
        >
          <RefreshCw className={cn(sourcesLoading && 'animate-spin')} aria-hidden="true" />
          刷新日志列表
        </Button>
      </div>

      {noProjects ? (
        <Card className="p-10">
          <EmptyState
            icon={<Terminal className="size-6" />}
            title="还没有项目"
            description="先在「项目概览」里新建项目，并在项目配置的「日志」页签填日志文件与历史目录。"
          />
        </Card>
      ) : (
        <>
          <Card className="shrink-0 space-y-3 p-3 sm:p-4">
            <div className="flex flex-col gap-3 md:flex-row md:items-end">
              <div className="min-w-0 flex-1 space-y-1.5">
                <label htmlFor="logs-project" className="text-xs font-medium text-muted-foreground">项目</label>
                <Select
                  id="logs-project"
                  value={projectId}
                  onChange={(event) => setProjectId(event.target.value)}
                  aria-label="选择项目"
                >
                  {projects.map((item) => (
                    <option key={item.id} value={item.id}>{item.name || item.id}（{item.id}）</option>
                  ))}
                </Select>
              </div>
              <div className="min-w-0 space-y-1.5 md:w-56">
                <label htmlFor="logs-host" className="text-xs font-medium text-muted-foreground">主机</label>
                {hosts.length > 1 ? (
                  <Select
                    id="logs-host"
                    value={effectiveHost}
                    onChange={(event) => setHost(event.target.value)}
                    aria-label="选择主机"
                  >
                    {hosts.map((item) => <option key={item} value={item}>{item}</option>)}
                  </Select>
                ) : (
                  <Input id="logs-host" value={hosts[0]} readOnly className="font-mono text-xs" aria-label="主机" />
                )}
              </div>
              <Tabs value={tab} onValueChange={(value) => setTab(value as 'realtime' | 'history')} className="md:w-auto">
                <TabsList className="w-full md:w-auto">
                  <TabsTrigger value="realtime"><Terminal aria-hidden="true" />实时</TabsTrigger>
                  <TabsTrigger value="history"><FileText aria-hidden="true" />历史</TabsTrigger>
                </TabsList>
              </Tabs>
            </div>

            {tab === 'realtime' ? (
              <div className="flex flex-col gap-1.5 sm:flex-row sm:items-end">
                <div className="min-w-0 flex-1 space-y-1.5">
                  <span className="text-xs font-medium text-muted-foreground">日志源</span>
                  {sources.current.length ? (
                    <Select
                      value={currentSource?.id || ''}
                      onChange={(event) => setSourceId(event.target.value)}
                      aria-label="选择日志源"
                    >
                      {sources.current.map((item) => (
                        <option key={item.id} value={item.id}>{item.name}（{item.path.split('/').pop()}）</option>
                      ))}
                    </Select>
                  ) : (
                    <div className="rounded-lg border border-warning/30 bg-warning-soft px-3 py-2 text-xs text-warning">
                      项目没有可用的日志源。请到「项目概览 → 编辑项目 → 日志」里配置。
                    </div>
                  )}
                </div>
                {sources.history.length ? <Badge variant="outline" className="mb-2 w-fit">{sources.history.length} 个历史文件</Badge> : null}
              </div>
            ) : null}
          </Card>

          {sourcesError ? (
            <div className="flex shrink-0 items-start gap-2 rounded-xl border border-destructive/30 bg-destructive/10 px-4 py-3 text-sm text-destructive">
              <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              <span className="break-words">{sourcesError}</span>
            </div>
          ) : null}

          {tab === 'realtime' ? (
            currentSource ? (
              <div className="flex h-[60vh] min-h-[360px] flex-col lg:h-auto lg:min-h-0 lg:flex-1">
                <LogViewer
                  projectId={projectId}
                  projectName={project?.name || projectId}
                  source={currentSource}
                  host={effectiveHost}
                  hosts={hosts}
                  onHostChange={setHost}
                  onOpenSearch={() => setSearchSource(currentSource)}
                />
              </div>
            ) : (
              <Card className="p-10">
                <EmptyState
                  icon={<FileText className="size-6" />}
                  title="没有可显示的日志"
                  description="这个项目还没有配置当前日志文件。项目配置 → 日志 → 添加日志源，例如 {root}/logs/statistics-server-info.log。"
                />
              </Card>
            )
          ) : (
            <div className="min-h-0 lg:flex-1 lg:overflow-auto">
              <LogHistoryPanel
                projectId={projectId}
                host={effectiveHost}
                currentSources={sources.current}
                history={sources.history}
                errors={sources.errors || []}
                onSearch={(source) => setSearchSource(source)}
              />
            </div>
          )}
        </>
      )}

      <LogSearchDialog
        projectId={projectId}
        host={effectiveHost}
        source={searchSource}
        open={Boolean(searchSource)}
        onOpenChange={(open) => { if (!open) setSearchSource(null); }}
      />
    </div>
  );
}
