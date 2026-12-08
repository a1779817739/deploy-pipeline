import { useEffect, useState, type FormEvent } from 'react';
import { AlertTriangle, History, RefreshCw, RotateCcw, Server } from 'lucide-react';
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Input,
  Label,
  Spinner,
} from '@/components/ui';
import { usePanel } from '@/components/panel-provider';
import type { Project } from '@/lib/types';
import { cn } from '@/lib/utils';

export interface RollbackDialogProps {
  project: Project | null;
  onOpenChange(open: boolean): void;
}

export function RollbackDialog({ project, onOpenChange }: RollbackDialogProps) {
  const { statuses, refreshProject, runProjectAction } = usePanel();
  const [target, setTarget] = useState('');
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const open = Boolean(project);
  const status = project ? statuses[project.id] : undefined;
  const versions = Array.from(new Set((status?.versions ?? []).filter(Boolean)));

  useEffect(() => {
    if (!open || !project) return;
    let cancelled = false;
    setTarget('');
    setLoading(true);
    void refreshProject(project.id).finally(() => {
      if (!cancelled) setLoading(false);
    });
    return () => { cancelled = true; };
  }, [open, project?.id, refreshProject]);

  async function reloadVersions() {
    if (!project || loading) return;
    setLoading(true);
    await refreshProject(project.id);
    setLoading(false);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!project || submitting) return;
    setSubmitting(true);
    try {
      await runProjectAction(project, 'rollback', target.trim());
      onOpenChange(false);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!submitting) onOpenChange(nextOpen);
      }}
    >
      <DialogContent
        size="default"
        showCloseButton={!submitting}
        className="flex max-h-[calc(100dvh_-_1rem)] flex-col gap-0 overflow-hidden p-0 sm:max-h-[calc(100dvh_-_2rem)] sm:max-w-lg"
        onEscapeKeyDown={(event) => {
          if (submitting) event.preventDefault();
        }}
      >
        <DialogHeader className="shrink-0 border-b border-border px-4 py-4 pr-12 text-left sm:px-6 sm:py-5">
          <div className="flex flex-wrap items-center gap-2">
            <DialogTitle>回滚项目</DialogTitle>
            {project ? <Badge variant="secondary" className="font-mono">{project.id}</Badge> : null}
          </div>
          <DialogDescription>
            {project ? `选择或输入要恢复的版本。留空将回滚到上一份可用备份。` : '选择回滚版本。'}
          </DialogDescription>
        </DialogHeader>

        {project ? (
          <form className="flex min-h-0 flex-1 flex-col" onSubmit={(event) => void handleSubmit(event)}>
            <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-4 py-5 sm:px-6 sm:py-6">
              <div className="flex flex-wrap items-center gap-2 rounded-xl border border-border bg-muted/30 p-3 text-xs text-muted-foreground">
                <Server className="size-4 shrink-0" aria-hidden="true" />
                <span className="font-medium text-foreground">{project.name || project.id}</span>
                {status?.host ? <span className="break-all">· {status.host}</span> : null}
                {status?.current ? <Badge variant="outline" className="max-w-full break-all font-mono">当前 {status.current}</Badge> : null}
              </div>

              <div className="space-y-2">
                <div className="flex items-center justify-between gap-3">
                  <Label htmlFor="rollback-target" className="text-[13px]">回滚目标</Label>
                  <Button type="button" variant="ghost" size="sm" onClick={() => void reloadVersions()} disabled={loading || submitting}>
                    <RefreshCw className={cn('size-3.5', loading && 'animate-spin')} aria-hidden="true" />
                    刷新版本
                  </Button>
                </div>
                <Input
                  id="rollback-target"
                  name="target"
                  list="rollback-available-versions"
                  value={target}
                  onChange={(event) => setTarget(event.target.value)}
                  placeholder="留空 = 上一版，或输入版本号 / 备份时间戳"
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  disabled={submitting}
                  className="font-mono"
                />
                <datalist id="rollback-available-versions">
                  {versions.map((version) => <option key={version} value={version} />)}
                </datalist>
                <p className="text-xs leading-relaxed text-muted-foreground">
                  可点击下方版本自动填入，也可以直接输入服务器备份时间戳。
                </p>
              </div>

              <div className="space-y-3">
                <div className="flex items-center gap-2 text-sm font-medium text-foreground">
                  <History className="size-4 text-muted-foreground" aria-hidden="true" />
                  可用版本
                  <span className="text-xs font-normal text-muted-foreground">({versions.length})</span>
                </div>

                {loading && versions.length === 0 ? (
                  <div className="flex items-center justify-center gap-2 rounded-xl border border-dashed border-border py-8 text-sm text-muted-foreground">
                    <Spinner size="sm" label="正在读取版本" />
                    正在读取服务器备份…
                  </div>
                ) : versions.length > 0 ? (
                  <div className="grid max-h-56 gap-2 overflow-y-auto pr-1 sm:grid-cols-2">
                    {versions.map((version) => {
                      const selected = target.trim() === version;
                      return (
                        <button
                          key={version}
                          type="button"
                          onClick={() => setTarget(version)}
                          disabled={submitting}
                          aria-pressed={selected}
                          className={cn(
                            'min-w-0 rounded-lg border px-3 py-2 text-left font-mono text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:opacity-50',
                            selected
                              ? 'border-primary bg-primary/10 text-foreground'
                              : 'border-border bg-background text-muted-foreground hover:border-primary/40 hover:bg-accent hover:text-foreground',
                          )}
                        >
                          <span className="block break-all">{version}</span>
                        </button>
                      );
                    })}
                  </div>
                ) : (
                  <div className="rounded-xl border border-dashed border-border bg-muted/20 px-4 py-6 text-center text-xs leading-relaxed text-muted-foreground">
                    未获取到可用版本。仍可留空回滚到上一版，或手动输入备份时间戳。
                  </div>
                )}

                {status?.error ? (
                  <div role="status" className="flex items-start gap-2 rounded-lg border border-warning/30 bg-warning-soft px-3 py-2 text-xs leading-relaxed text-warning">
                    <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                    <span className="break-words">版本状态读取失败：{status.error}</span>
                  </div>
                ) : null}
              </div>

              <div className="flex items-start gap-2 rounded-xl border border-warning/30 bg-warning-soft p-3 text-xs leading-relaxed text-warning">
                <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                <p>回滚会覆盖目标主机上的当前部署目录，并按项目配置重启应用。请确认所选版本无误。</p>
              </div>
            </div>

            <DialogFooter className="shrink-0 border-t border-border bg-muted/20 px-4 py-3 sm:px-6">
              <Button type="button" variant="ghost" onClick={() => onOpenChange(false)} disabled={submitting}>取消</Button>
              <Button type="submit" disabled={submitting} aria-busy={submitting}>
                {submitting ? <Spinner size="sm" label="正在提交回滚" /> : <RotateCcw aria-hidden="true" />}
                {submitting ? '提交中…' : '执行回滚'}
              </Button>
            </DialogFooter>
          </form>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
