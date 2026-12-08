import { useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { Crosshair, FileArchive, FileText, History, Server } from 'lucide-react';
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui';
import { usePanel } from '@/components/panel-provider';
import {
  actionLabel,
  formatDateTime,
  formatDuration,
  formatFileSize,
  formatRelativeTime,
} from '@/lib/format';
import type { HistoryRecord } from '@/lib/types';
import { cn } from '@/lib/utils';
import { copyText, CopyButton } from './dialog-shared';
import { JobLogDialog } from './job-log-dialog';

export interface BuildDetailDialogProps {
  record: HistoryRecord | null;
  onOpenChange(open: boolean): void;
}

type DetailRowProps = {
  label: string;
  value: ReactNode;
  copyValue?: string;
  hint?: string;
  mono?: boolean;
  full?: boolean;
};

function DetailRow({ label, value, copyValue, hint, mono, full }: DetailRowProps) {
  return (
    <div className={cn('min-w-0 rounded-xl border border-border bg-muted/20 p-3', full && 'sm:col-span-2')}>
      <div className="mb-1.5 flex items-center gap-2">
        <span className="text-xs font-medium text-muted-foreground">{label}</span>
        {copyValue ? <CopyButton text={copyValue} label={`复制${label}`} size="icon" className="ml-auto size-7 text-muted-foreground" /> : null}
      </div>
      <div
        className={cn(
          'flex min-w-0 flex-wrap items-center gap-2 text-sm leading-relaxed text-foreground',
          mono && 'font-mono text-[13px]',
        )}
        title={hint}
      >
        {value}
      </div>
    </div>
  );
}

export function BuildDetailDialog({ record, onOpenChange }: BuildDetailDialogProps) {
  const { projects } = usePanel();
  const navigate = useNavigate();
  const [logOpen, setLogOpen] = useState(false);
  const project = record ? projects.find((item) => item.id === record.project) : undefined;
  const projectName = project?.name || record?.project || '未知项目';
  const rollback = record?.action === 'rollback';
  const sha256 = record?.sha256 && record.sha256 !== '-'
    ? record.sha256
    : record?.content_sha && record.content_sha !== '-'
      ? record.content_sha
      : '';
  const hosts = record?.hosts?.join(', ') ?? '';
  const packageText = record?.pkg
    ? `${record.pkg}${record.pkg_exists ? `（${formatFileSize(record.pkg_size)}）` : '（已清理）'}`
    : '';
  const logDisabled = !record?.job || record.log_exists === false;

  function detailText(): string {
    if (!record) return '';
    const lines = [
      `项目：${projectName}（${record.project}）`,
      `操作：${actionLabel(record.action)}`,
      `时间：${formatDateTime(record.time)}`,
      `版本：${record.version || '—'}${record.version_inferred ? '（推断）' : ''}`,
      `提交：${record.commit || '—'}`,
      `sha256：${sha256 || '—'}`,
      `主机：${hosts || '—'}`,
    ];
    if (record.target) lines.push(`回滚目标：${record.target}`);
    if (project?.remote_root) lines.push(`部署目录：${project.remote_root}`);
    if (record.pkg) lines.push(`产物包：${packageText}`);
    if (record.duration !== null && record.duration !== undefined) lines.push(`用时：${formatDuration(record.duration)}`);
    if (record.job) lines.push(`作业 ID：${record.job}`);
    return lines.join('\n');
  }

  function locateProject() {
    if (!record) return;
    const projectId = record.project;
    onOpenChange(false);
    navigate(`/projects?focus=${encodeURIComponent(projectId)}`);
    window.dispatchEvent(new CustomEvent('panel:locate-project', { detail: { projectId } }));
    window.setTimeout(() => {
      const escapedId = typeof CSS !== 'undefined' && typeof CSS.escape === 'function'
        ? CSS.escape(projectId)
        : projectId.replace(/["\\]/g, '\\$&');
      let element = document.querySelector<HTMLElement>(`[data-project-id="${escapedId}"]`)
        ?? document.getElementById(`project-${projectId}`);
      if (!element) {
        const exactIdNode = Array.from(document.querySelectorAll<HTMLElement>('article span, article button, div.border-b span, div.border-b button, article code, div.border-b code'))
          .find((node) => node.textContent?.trim() === projectId);
        const container = exactIdNode?.closest('article') ?? exactIdNode?.closest('div.border-b');
        element = container instanceof HTMLElement ? container : null;
      }
      if (!element) return;
      element.scrollIntoView({ behavior: 'smooth', block: 'center' });
      element.classList.add('ring-2', 'ring-primary', 'ring-offset-2', 'ring-offset-background');
      window.setTimeout(() => {
        element.classList.remove('ring-2', 'ring-primary', 'ring-offset-2', 'ring-offset-background');
      }, 2200);
    }, 120);
  }

  return (
    <>
    <Dialog open={Boolean(record)} onOpenChange={onOpenChange}>
      <DialogContent
        size="lg"
        className="flex max-h-[calc(100dvh_-_1rem)] flex-col gap-0 overflow-hidden p-0 sm:max-h-[calc(100dvh_-_2rem)] sm:max-w-2xl"
      >
        <DialogHeader className="shrink-0 border-b border-border px-4 py-4 pr-12 text-left sm:px-6 sm:py-5">
          <div className="flex flex-wrap items-center gap-2">
            <DialogTitle>构建详情</DialogTitle>
            {record ? <Badge variant={rollback ? 'warning' : 'success'}>{actionLabel(record.action)}</Badge> : null}
            {record?.pkg && !record.pkg_exists ? <Badge variant="warning">产物包已清理</Badge> : null}
          </div>
          <DialogDescription className="break-words">
            {record ? `${projectName} · ${formatDateTime(record.time)}` : '查看一次构建或回滚的完整信息。'}
          </DialogDescription>
        </DialogHeader>

        {record ? (
          <>
            <div className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6 sm:py-6">
              <div className="mb-5 flex items-center gap-3 rounded-xl border border-border bg-muted/30 p-3">
                <span className={cn('flex size-10 shrink-0 items-center justify-center rounded-xl', rollback ? 'bg-warning-soft text-warning' : 'bg-success-soft text-success')}>
                  {rollback ? <History className="size-5" aria-hidden="true" /> : <FileArchive className="size-5" aria-hidden="true" />}
                </span>
                <div className="min-w-0">
                  <div className="truncate text-sm font-semibold text-foreground">{projectName}</div>
                  <div className="truncate font-mono text-xs text-muted-foreground">{record.project}</div>
                </div>
                <Badge variant="outline" className="ml-auto shrink-0">{formatRelativeTime(record.time)}</Badge>
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                <DetailRow
                  label="时间"
                  value={formatDateTime(record.time)}
                  hint={`原始时间：${record.time || '—'}`}
                />
                <DetailRow
                  label="版本号"
                  value={record.version ? (
                    <span className="flex min-w-0 flex-wrap items-center gap-2">
                      <span className="break-all">{record.version}</span>
                      {record.version_inferred ? (
                        <Badge variant="secondary" title="旧记录没有直接写入版本号，按发布 / 回滚顺序推算">推断</Badge>
                      ) : null}
                    </span>
                  ) : '—'}
                  copyValue={record.version || undefined}
                  mono
                  full
                />
                <DetailRow
                  label="提交"
                  value={record.commit && record.commit !== '-' ? <span className="break-all">{record.commit}</span> : '—'}
                  copyValue={record.commit && record.commit !== '-' ? record.commit : undefined}
                  hint="有 git 时是 commit，没有 git 时是产物内容摘要"
                  mono
                  full
                />
                <DetailRow
                  label="SHA256"
                  value={sha256 ? <span className="break-all">{sha256}</span> : '—'}
                  copyValue={sha256 || undefined}
                  mono
                  full
                />
                <DetailRow
                  label="主机"
                  value={hosts ? <span className="break-all">{hosts}</span> : '—'}
                  copyValue={hosts || undefined}
                  mono
                />
                <DetailRow
                  label="部署目录"
                  value={project?.remote_root ? <span className="break-all">{project.remote_root}</span> : '—'}
                  copyValue={project?.remote_root || undefined}
                  mono
                />
                <DetailRow
                  label="产物包"
                  value={record.pkg ? (
                    <span className="flex min-w-0 flex-wrap items-center gap-2">
                      <FileArchive className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                      <span className="break-all">{packageText}</span>
                    </span>
                  ) : '—'}
                  copyValue={record.pkg || undefined}
                  mono
                  full
                />
                {rollback && record.target ? (
                  <DetailRow label="回滚目标" value={<span className="break-all">{record.target}</span>} copyValue={record.target} mono full />
                ) : null}
                <DetailRow label="用时" value={formatDuration(record.duration)} />
                <DetailRow
                  label="作业 ID"
                  value={record.job ? <span className="break-all">{record.job}</span> : '—'}
                  copyValue={record.job || undefined}
                  mono
                />
              </div>

              <div className="mt-4 flex items-start gap-2 text-xs leading-relaxed text-muted-foreground">
                <Server className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                部署目录来自当前项目配置；历史记录中的主机与产物信息保存于作业完成时。
              </div>
            </div>

            <DialogFooter className="shrink-0 flex-wrap border-t border-border bg-muted/20 px-4 py-3 sm:px-6">
              <Button type="button" variant="ghost" size="sm" onClick={locateProject}>
                <Crosshair aria-hidden="true" />
                定位项目
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={logDisabled}
                title={logDisabled
                  ? (record?.job ? '这次作业的日志已被清理' : '这条历史没有关联作业')
                  : '查看这次构建/部署的完整输出'}
                onClick={() => setLogOpen(true)}
              >
                <FileText aria-hidden="true" />
                查看日志
              </Button>
              <Button type="button" variant="ghost" size="sm" onClick={() => void copyText(detailText(), '构建详情已复制')}>
                复制详情
              </Button>
              <Button type="button" variant="outline" size="sm" onClick={() => onOpenChange(false)}>关闭</Button>
            </DialogFooter>
          </>
        ) : null}
      </DialogContent>
    </Dialog>

    <JobLogDialog
      jobId={record?.job || null}
      open={logOpen}
      onOpenChange={setLogOpen}
    />
    </>
  );
}
