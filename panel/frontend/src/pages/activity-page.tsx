import { useCallback, useEffect, useMemo, useState } from 'react';
import { ArrowUp, ChevronRight, Clock3, Copy, FileText, RefreshCw, RotateCcw, Server } from 'lucide-react';
import { toast } from 'sonner';
import { Badge } from '@/components/ui';
import { Button } from '@/components/ui';
import { Card } from '@/components/ui';
import { Input } from '@/components/ui';
import { Select } from '@/components/ui';
import { usePanel } from '@/components/panel-provider';
import { useAppUI } from '@/components/app-ui';
import { JobLogDialog } from '@/components/dialogs/job-log-dialog';
import { loadLogs } from '@/lib/api';
import { actionLabel, formatDateTime, formatFileSize, formatRelativeTime, shortVersion } from '@/lib/format';
import type { JobLogMeta } from '@/lib/types';
import { cn } from '@/lib/utils';

export function ActivityPage() {
  const { history, historyTotal, projects, loading } = usePanel();
  const { openDetail } = useAppUI();
  const [projectFilter, setProjectFilter] = useState('all');
  const [actionFilter, setActionFilter] = useState('all');
  const [query, setQuery] = useState('');
  // 落盘的作业日志（演练 / 仅打包不进历史，只有这里能看到）
  const [logs, setLogs] = useState<JobLogMeta[]>([]);
  const [logsLoading, setLogsLoading] = useState(false);
  const [logJobId, setLogJobId] = useState<string | null>(null);
  const [logsRefresh, setLogsRefresh] = useState(0);

  const refreshLogs = useCallback(async () => {
    setLogsLoading(true);
    try {
      const response = await loadLogs({ limit: 40 });
      setLogs(response.items || []);
    } catch (_) {
      setLogs([]);
    } finally {
      setLogsLoading(false);
    }
  }, []);

  useEffect(() => {
    // 历史变了（刚发布/回滚完）就顺手刷一下日志列表
    void refreshLogs();
  }, [refreshLogs, history.length, logsRefresh]);

  const visibleLogs = useMemo(
    () => logs.filter((item) => projectFilter === 'all' || item.project === projectFilter),
    [logs, projectFilter],
  );

  const filtered = useMemo(() => {
    const keyword = query.trim().toLowerCase();
    return history.filter((record) => {
      if (projectFilter !== 'all' && record.project !== projectFilter) return false;
      if (actionFilter !== 'all' && record.action !== actionFilter) return false;
      if (!keyword) return true;
      return [record.project, record.version, record.commit, (record.hosts || []).join(' ')]
        .join(' ')
        .toLowerCase()
        .includes(keyword);
    });
  }, [history, projectFilter, actionFilter, query]);

  const stats = useMemo(() => ({
    total: historyTotal,
    deploys: history.filter((record) => record.action === 'deploy').length,
    rollbacks: history.filter((record) => record.action === 'rollback').length,
    projects: new Set(history.map((record) => record.project)).size,
  }), [history, historyTotal]);

  async function copy(value: string) {
    try {
      await navigator.clipboard.writeText(value);
      toast.success('已复制');
    } catch (_) {
      toast.error('复制失败，请手动选择');
    }
  }

  if (loading) {
    return <div className="space-y-4">{[0, 1, 2, 3].map((item) => <div key={item} className="h-24 animate-pulse rounded-xl border border-border bg-card" />)}</div>;
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-foreground">最近活动</h1>
        <p className="mt-1 text-sm text-muted-foreground">按时间追踪发布与回滚记录，点击任意条目查看构建详情。</p>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {[
          { label: '全部记录', value: stats.total, icon: Clock3 },
          { label: '发布记录', value: stats.deploys, icon: ArrowUp },
          { label: '回滚记录', value: stats.rollbacks, icon: RotateCcw },
          { label: '涉及项目', value: stats.projects, icon: Server },
        ].map((stat) => {
          const Icon = stat.icon;
          return (
            <Card key={stat.label} className="p-4">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-muted-foreground">{stat.label}</span>
                <Icon className="size-4 text-muted-foreground" />
              </div>
              <div className="mt-3 text-2xl font-semibold tracking-tight">{stat.value}</div>
            </Card>
          );
        })}
      </div>

      <div className="flex flex-col gap-3 rounded-xl border border-border bg-card p-3 md:flex-row md:items-center">
        <div className="relative flex-1">
          <Input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索项目、版本、提交或主机…" />
        </div>
        <div className="flex gap-2">
          <Select value={projectFilter} onChange={(event) => setProjectFilter(event.target.value)} className="w-full md:w-44" aria-label="按项目筛选">
            <option value="all">全部项目</option>
            {projects.map((project) => <option key={project.id} value={project.id}>{project.name || project.id}</option>)}
          </Select>
          <Select value={actionFilter} onChange={(event) => setActionFilter(event.target.value)} className="w-full md:w-32" aria-label="按动作筛选">
            <option value="all">全部动作</option>
            <option value="deploy">发布</option>
            <option value="rollback">回滚</option>
          </Select>
        </div>
      </div>

      <Card className="overflow-hidden">
        {filtered.length === 0 ? (
          <div className="flex flex-col items-center justify-center px-6 py-20 text-center">
            <div className="flex size-14 items-center justify-center rounded-2xl bg-muted text-muted-foreground"><Clock3 className="size-6" /></div>
            <h2 className="mt-4 text-base font-semibold">暂无匹配记录</h2>
            <p className="mt-1 text-sm text-muted-foreground">调整筛选条件，或先发布一个项目。</p>
          </div>
        ) : (
          <div className="divide-y divide-border">
            {filtered.map((record, index) => {
              const project = projects.find((item) => item.id === record.project);
              const rollback = record.action === 'rollback';
              return (
                <div
                  key={`${record.time}-${record.project}-${index}`}
                  role="button"
                  tabIndex={0}
                  onClick={() => openDetail(record)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault();
                      openDetail(record);
                    }
                  }}
                  className="group flex w-full cursor-pointer items-start gap-4 px-4 py-4 text-left transition-colors hover:bg-muted/40 sm:px-5"
                >
                  <div className={cn('mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-xl', rollback ? 'bg-warning-soft text-warning' : 'bg-success-soft text-success')}>
                    {rollback ? <RotateCcw className="size-4" /> : <ArrowUp className="size-4" />}
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold text-foreground">{project?.name || record.project}</span>
                      <Badge variant="outline" className={cn('border-transparent', rollback ? 'bg-warning-soft text-warning' : 'bg-success-soft text-success')}>{actionLabel(record.action)}</Badge>
                      {record.version_inferred && <Badge variant="outline" className="border-transparent bg-warning-soft text-warning">版本推断</Badge>}
                    </div>
                    <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                      <code className="font-mono text-[11px] text-foreground">{shortVersion(record.version || '', 36) || '—'}</code>
                      <span>{formatDateTime(record.time)}</span>
                      {record.hosts?.length ? <span className="inline-flex items-center gap-1"><Server className="size-3" />{record.hosts.join(', ')}</span> : null}
                      {record.pkg ? <span>{record.pkg_exists ? formatFileSize(record.pkg_size) : '产物包已清理'}</span> : null}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-2 self-center">
                    <span className="hidden text-xs text-muted-foreground sm:inline">{formatRelativeTime(record.time)}</span>
                    {record.version && (
                      <Button
                        variant="ghost"
                        size="icon"
                        className="size-8 opacity-0 group-hover:opacity-100"
                        onClick={(event) => { event.stopPropagation(); void copy(record.version || ''); }}
                        aria-label="复制版本号"
                      >
                        <Copy className="size-3.5" />
                      </Button>
                    )}
                    <ChevronRight className="size-4 text-muted-foreground transition-transform group-hover:translate-x-0.5" />
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Card>

      <Card className="overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-4 py-3 sm:px-5">
          <div className="min-w-0">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
              <FileText className="size-4 text-muted-foreground" aria-hidden="true" />
              作业日志（已落盘）
            </h2>
            <p className="mt-0.5 text-xs text-muted-foreground">
              发布 / 演练 / 仅打包 / 回滚的完整输出都写在 <code className="font-mono">data/logs/</code>，重启面板也还在；留最近 200 个。
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Badge variant="outline">{visibleLogs.length} 条</Badge>
            <Button
              variant="ghost"
              size="sm"
              disabled={logsLoading}
              onClick={() => setLogsRefresh((value) => value + 1)}
            >
              <RefreshCw className={cn('size-3.5', logsLoading && 'animate-spin')} aria-hidden="true" />
              刷新
            </Button>
          </div>
        </div>

        {visibleLogs.length === 0 ? (
          <div className="px-4 py-10 text-center text-sm text-muted-foreground">
            {logsLoading ? '读取中…' : '还没有作业日志，跑一次发布 / 演练就会出现。'}
          </div>
        ) : (
          <div className="max-h-80 divide-y divide-border overflow-auto">
            {visibleLogs.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setLogJobId(item.id)}
                className="flex w-full items-start gap-3 px-4 py-3 text-left transition-colors hover:bg-muted/40 sm:px-5"
              >
                <FileText className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-medium text-foreground">{actionLabel(item.action)}</span>
                    <Badge variant="outline">{item.project}</Badge>
                    {item.state ? (
                      <Badge
                        variant="outline"
                        className={cn(
                          'border-transparent',
                          item.state === 'success' && 'bg-success-soft text-success',
                          item.state === 'failed' && 'bg-danger-soft text-destructive',
                          item.state === 'canceled' && 'bg-muted text-muted-foreground',
                          (item.state === 'running' || item.state === 'queued') && 'bg-accent text-accent-foreground',
                        )}
                      >
                        {item.state}
                      </Badge>
                    ) : null}
                  </div>
                  <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                    <code className="font-mono text-[11px]">{item.id}</code>
                    <span>{item.started || '—'}</span>
                    {item.lines ? <span>{item.lines} 行</span> : null}
                    {item.size ? <span>{formatFileSize(item.size)}</span> : null}
                  </div>
                </div>
                <ChevronRight className="mt-1 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
              </button>
            ))}
          </div>
        )}
      </Card>

      <JobLogDialog
        jobId={logJobId}
        open={Boolean(logJobId)}
        onOpenChange={(open) => { if (!open) setLogJobId(null); }}
      />
    </div>
  );
}
