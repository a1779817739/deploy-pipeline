import { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, ArrowUpRight, History, RefreshCw, RotateCcw } from 'lucide-react';
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  EmptyState,
  Spinner,
} from '@/components/ui';
import { useAppUI } from '@/components/app-ui';
import { usePanel } from '@/components/panel-provider';
import { actionLabel, formatDateTime, formatFileSize, formatRelativeTime, shortCommit } from '@/lib/format';
import type { HistoryRecord, Project } from '@/lib/types';
import { cn } from '@/lib/utils';
import { copyText, CopyButton } from './dialog-shared';

export interface HistoryDialogProps {
  project: Project | null;
  onOpenChange(open: boolean): void;
}

export function HistoryDialog({ project, onOpenChange }: HistoryDialogProps) {
  const { loadProjectHistory, history, historyCounts } = usePanel();
  const { openDetail } = useAppUI();
  const [items, setItems] = useState<HistoryRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const requestRef = useRef(0);
  const historyRef = useRef(history);
  const countsRef = useRef(historyCounts);
  historyRef.current = history;
  countsRef.current = historyCounts;
  const open = Boolean(project);
  const projectId = project?.id;

  const load = useCallback(async () => {
    if (!projectId) return;
    const requestId = ++requestRef.current;
    setLoading(true);
    setError('');
    setNote('');
    try {
      const records = await loadProjectHistory(projectId);
      if (requestId !== requestRef.current) return;
      setItems(records);
      setTotal(countsRef.current[projectId] ?? records.length);
    } catch (loadError) {
      if (requestId !== requestRef.current) return;
      const cached = historyRef.current.filter((record) => record.project === projectId);
      const message = loadError instanceof Error ? loadError.message : String(loadError);
      setItems(cached);
      setTotal(countsRef.current[projectId] ?? cached.length);
      setNote('无法读取完整历史，当前仅显示最近缓存记录。');
      setError(message);
    } finally {
      if (requestId === requestRef.current) setLoading(false);
    }
  }, [projectId, loadProjectHistory]);

  useEffect(() => {
    if (!project || !projectId) return;
    setItems([]);
    setTotal(0);
    void load();
    return () => { requestRef.current += 1; };
  }, [open, project, projectId, load]);

  function showDetail(record: HistoryRecord) {
    onOpenChange(false);
    openDetail(record);
  }

  async function copyVersions() {
    const value = items.map((record) => record.version || '—').join('\n');
    await copyText(value || '（没有记录）', value ? '版本号列表已复制' : '暂无版本号');
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        size="xl"
        className="flex max-h-[calc(100dvh_-_1rem)] flex-col gap-0 overflow-hidden p-0 sm:max-h-[calc(100dvh_-_2rem)] sm:max-w-3xl"
      >
        <DialogHeader className="shrink-0 border-b border-border px-4 py-4 pr-12 text-left sm:px-6 sm:py-5">
          <div className="flex flex-wrap items-center gap-2">
            <DialogTitle>历史版本</DialogTitle>
            {project ? <Badge variant="secondary" className="font-mono">{project.id}</Badge> : null}
          </div>
          <DialogDescription>
            {project ? `${project.name || project.id} 的发布与回滚记录，按时间倒序排列。` : '查看项目的发布与回滚记录。'}
          </DialogDescription>
        </DialogHeader>

        {project ? (
          <>
            <div className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6 sm:py-6">
              <div className="mb-5 flex flex-col gap-2 rounded-xl border border-border bg-muted/30 p-3 text-xs text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
                <div className="flex items-center gap-2">
                  <History className="size-4 shrink-0" aria-hidden="true" />
                  <span>共 <strong className="font-semibold text-foreground">{total}</strong> 条记录</span>
                  {loading ? <Spinner size="sm" label="正在刷新历史" /> : null}
                </div>
                {project.remote_root ? <code className="break-all font-mono text-[11px]">{project.remote_root}</code> : null}
              </div>

              {note || error ? (
                <div role="status" className="mb-4 flex items-start gap-2 rounded-lg border border-warning/30 bg-warning-soft px-3 py-2 text-xs leading-relaxed text-warning">
                  <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                  <div className="min-w-0 break-words">
                    {note ? <p>{note}</p> : null}
                    {error ? <p className="mt-0.5 opacity-80">{error}</p> : null}
                  </div>
                </div>
              ) : null}

              {loading && items.length === 0 ? (
                <div className="flex items-center justify-center gap-2 rounded-xl border border-dashed border-border py-14 text-sm text-muted-foreground">
                  <Spinner label="正在读取历史" />
                  正在读取历史记录…
                </div>
              ) : items.length === 0 ? (
                <EmptyState
                  icon={<History aria-hidden="true" />}
                  title="还没有发布记录"
                  description="发布项目后，这里会按时间倒序列出版本、提交与产物信息。"
                />
              ) : (
                <div className="space-y-2.5">
                  {items.map((record, index) => {
                    const rollback = record.action === 'rollback';
                    const ActionIcon = rollback ? RotateCcw : ArrowUpRight;
                    const latest = index === 0 && !rollback;
                    return (
                      <div
                        key={`${record.time}-${record.job || index}`}
                        className={cn(
                          'group flex overflow-hidden rounded-xl border bg-card transition-colors hover:border-primary/30 hover:bg-accent/30',
                          latest && 'border-primary/30 bg-primary/[0.03]',
                        )}
                      >
                        <button
                          type="button"
                          onClick={() => showDetail(record)}
                          className="flex min-w-0 flex-1 items-start gap-3 px-3 py-3 text-left outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring sm:gap-4 sm:px-4 sm:py-4"
                          aria-label={`查看 ${record.version || record.time} 的构建详情`}
                        >
                          <span
                            className={cn(
                              'mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg',
                              rollback ? 'bg-warning-soft text-warning' : 'bg-success-soft text-success',
                            )}
                          >
                            <ActionIcon className="size-4" aria-hidden="true" />
                          </span>
                          <span className="min-w-0 flex-1 space-y-2">
                            <span className="flex flex-wrap items-center gap-2">
                              <Badge variant={rollback ? 'warning' : 'success'}>{actionLabel(record.action)}</Badge>
                              {latest ? <Badge variant="outline">最新</Badge> : null}
                              {record.version_inferred ? (
                                <Badge variant="secondary" title="旧记录没有直接写入版本号，按发布 / 回滚顺序推算">推断</Badge>
                              ) : null}
                              <span className="ml-auto text-xs text-muted-foreground">{formatRelativeTime(record.time)}</span>
                            </span>
                            <span className="block break-all font-mono text-sm font-medium text-foreground">
                              {record.version || '—'}
                            </span>
                            <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                              <span>{formatDateTime(record.time)}</span>
                              {shortCommit(record.commit) ? <span className="font-mono">{shortCommit(record.commit)}</span> : null}
                              {record.hosts?.length ? <span className="break-all">{record.hosts.join(', ')}</span> : null}
                              {record.pkg ? (
                                <span>{record.pkg_exists ? `包 ${formatFileSize(record.pkg_size)}` : '包已清理'}</span>
                              ) : null}
                              {record.target ? <span className="break-all">目标 {record.target}</span> : null}
                            </span>
                          </span>
                        </button>
                        <div className="flex shrink-0 items-center border-l border-border px-1.5">
                          <CopyButton
                            text={record.version || ''}
                            label={record.version ? '复制版本号' : '暂无版本号'}
                            size="icon"
                            className="text-muted-foreground"
                            disabled={!record.version}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            <DialogFooter className="shrink-0 flex-wrap border-t border-border bg-muted/20 px-4 py-3 sm:px-6">
              <Button type="button" variant="ghost" size="sm" onClick={() => void load()} disabled={loading}>
                <RefreshCw className={cn('size-4', loading && 'animate-spin')} aria-hidden="true" />
                刷新
              </Button>
              <Button type="button" variant="ghost" size="sm" onClick={() => void copyVersions()} disabled={items.length === 0}>
                复制版本号
              </Button>
              <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>关闭</Button>
            </DialogFooter>
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
