import { useEffect, useState } from 'react';
import { FileText } from 'lucide-react';
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Spinner,
} from '@/components/ui';
import { loadJobLog } from '@/lib/api';
import { formatFileSize } from '@/lib/format';
import type { JobLog } from '@/lib/types';
import { copyText } from './dialog-shared';

export interface JobLogDialogProps {
  /** 作业 id（历史记录里的「作业 ID」）。null 时不发请求。 */
  jobId: string | null;
  open: boolean;
  onOpenChange(open: boolean): void;
}

/**
 * 查看一次作业落盘在 data/logs/ 里的完整输出。
 *
 * 日志是文件（不是内存里的 JOBS），所以面板重启、浏览器关掉之后照样能翻；
 * 打开时才拉取，避免详情弹窗被一大段文本拖慢。
 */
export function JobLogDialog({ jobId, open, onOpenChange }: JobLogDialogProps) {
  const [log, setLog] = useState<JobLog | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open || !jobId) return;
    let cancelled = false;
    setLoading(true);
    setError('');
    setLog(null);
    loadJobLog(jobId)
      .then((data) => { if (!cancelled) setLog(data); })
      .catch((loadError) => {
        if (!cancelled) setError(loadError instanceof Error ? loadError.message : String(loadError));
      })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [open, jobId]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        size="lg"
        className="flex max-h-[calc(100dvh_-_1rem)] flex-col gap-0 overflow-hidden p-0 sm:max-h-[calc(100dvh_-_2rem)] sm:max-w-3xl"
      >
        <DialogHeader className="shrink-0 border-b border-border px-4 py-4 pr-12 text-left sm:px-6 sm:py-5">
          <div className="flex flex-wrap items-center gap-2">
            <DialogTitle className="flex items-center gap-2">
              <FileText className="size-4 text-muted-foreground" aria-hidden="true" />
              作业日志
            </DialogTitle>
            {log?.state ? <Badge variant="outline">{log.state}</Badge> : null}
            {log?.truncated ? <Badge variant="warning">已截断</Badge> : null}
          </div>
          <DialogDescription className="break-all font-mono text-xs">
            {jobId || '—'}
            {log?.started ? ` · ${log.started}` : ''}
            {log?.lines ? ` · ${log.lines} 行` : ''}
            {log?.size ? ` · ${formatFileSize(log.size)}` : ''}
          </DialogDescription>
        </DialogHeader>

        <div className="min-h-0 flex-1 overflow-auto bg-muted/30 px-4 py-4 sm:px-6">
          {loading ? (
            <div className="flex items-center gap-2 text-sm text-muted-foreground">
              <Spinner aria-hidden="true" /> 读取日志…
            </div>
          ) : error ? (
            <div className="text-sm text-destructive">{error}</div>
          ) : log ? (
            <>
              {log.truncated ? (
                <div className="mb-2 text-xs text-warning">
                  日志较大，这里只显示最后 1 MB；完整文件在面板的 data/logs/ 里。
                </div>
              ) : null}
              <pre className="whitespace-pre-wrap break-words font-mono text-[12px] leading-relaxed text-foreground">
                {log.text || '（这次作业没有任何输出）'}
              </pre>
            </>
          ) : null}
        </div>

        <DialogFooter className="shrink-0 flex-wrap border-t border-border bg-muted/20 px-4 py-3 sm:px-6">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={!log?.text}
            onClick={() => void copyText(log?.text || '', '日志已复制')}
          >
            复制日志
          </Button>
          <Button type="button" variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
