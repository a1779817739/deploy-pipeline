import { FileText, Plus, Sparkles, Trash2 } from 'lucide-react';
import { Button, Input, Label } from '@/components/ui';
import { defaultLogSources } from '@/lib/log-utils';
import type { LogSourceConfig } from '@/lib/types';

export interface LogSourcesEditorProps {
  value: LogSourceConfig[];
  onChange: (next: LogSourceConfig[]) => void;
  /** 当前项目 id，用于「按项目 ID 自动填充」 */
  projectId: string;
}

function updateRow(
  rows: LogSourceConfig[],
  index: number,
  patch: Partial<LogSourceConfig>,
): LogSourceConfig[] {
  return rows.map((row, i) => (i === index ? { ...row, ...patch } : row));
}

/**
 * 项目弹窗里的「实时日志」小节。
 *
 * 每个服务日志文件名不同，所以这里不写死 app.log：一行 = 一个日志源，
 * 当前文件 + 历史目录 + 历史通配都由用户填写（支持 {root}/{id} 占位）。
 */
export function LogSourcesEditor({ value, onChange, projectId }: LogSourcesEditorProps) {
  function addRow() {
    const nextIndex = value.length + 1;
    onChange([
      ...value,
      {
        id: `log${nextIndex}`,
        name: '',
        path: '',
        history_dir: '',
        history_glob: '',
        encoding: 'utf-8',
      },
    ]);
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-xs leading-relaxed text-muted-foreground">
          支持 <code className="font-mono">{'{root}'}</code>（部署根目录）和{' '}
          <code className="font-mono">{'{id}'}</code>（项目 ID）占位。
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => onChange(defaultLogSources(projectId))}
            disabled={!projectId.trim()}
            title={projectId.trim() ? '按项目 ID 生成 info/error 两行' : '先填写项目 ID'}
          >
            <Sparkles aria-hidden="true" />
            按项目 ID 自动填充
          </Button>
          <Button type="button" variant="secondary" size="sm" onClick={addRow}>
            <Plus aria-hidden="true" />
            添加日志源
          </Button>
        </div>
      </div>

      {value.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border bg-muted/20 px-4 py-8 text-center">
          <FileText className="mx-auto size-6 text-muted-foreground" aria-hidden="true" />
          <p className="mt-2 text-sm font-medium text-foreground">还没有配置日志源</p>
          <p className="mt-1 text-xs text-muted-foreground">
            不配置时会按项目 ID 自动推导 info/error 两行；也可以点「按项目 ID 自动填充」先看看默认值。
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {value.map((row, index) => (
            <div
              key={index}
              className="rounded-xl border border-border bg-background p-3"
            >
              <div className="mb-3 flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-foreground">
                  日志源 {index + 1}
                  {row.id ? <span className="ml-2 font-mono text-[11px] text-muted-foreground">{row.id}</span> : null}
                </span>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className="size-7 text-muted-foreground hover:text-destructive"
                  onClick={() => onChange(value.filter((_, i) => i !== index))}
                  aria-label={`删除日志源 ${index + 1}`}
                >
                  <Trash2 aria-hidden="true" />
                </Button>
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label htmlFor={`log-name-${index}`} className="text-xs">名称</Label>
                  <Input
                    id={`log-name-${index}`}
                    value={row.name ?? ''}
                    onChange={(event) => onChange(updateRow(value, index, { name: event.target.value }))}
                    placeholder={index === 0 ? 'info 日志' : 'error 日志'}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor={`log-id-${index}`} className="text-xs">标识</Label>
                  <Input
                    id={`log-id-${index}`}
                    value={row.id}
                    onChange={(event) => onChange(updateRow(value, index, { id: event.target.value }))}
                    placeholder={index === 0 ? 'info' : 'error'}
                    className="font-mono"
                  />
                </div>
                <div className="space-y-1.5 sm:col-span-2">
                  <Label htmlFor={`log-path-${index}`} className="text-xs">
                    当前日志文件 <span className="text-destructive" aria-hidden="true">*</span>
                  </Label>
                  <Input
                    id={`log-path-${index}`}
                    value={row.path}
                    onChange={(event) => onChange(updateRow(value, index, { path: event.target.value }))}
                    placeholder="{root}/logs/statistics-server-info.log"
                    className="font-mono"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor={`log-history-dir-${index}`} className="text-xs">历史目录</Label>
                  <Input
                    id={`log-history-dir-${index}`}
                    value={row.history_dir ?? ''}
                    onChange={(event) => onChange(updateRow(value, index, { history_dir: event.target.value }))}
                    placeholder="{root}/logs/info"
                    className="font-mono"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor={`log-history-glob-${index}`} className="text-xs">历史文件通配</Label>
                  <Input
                    id={`log-history-glob-${index}`}
                    value={row.history_glob ?? ''}
                    onChange={(event) => onChange(updateRow(value, index, { history_glob: event.target.value }))}
                    placeholder="{id}-info-*.log"
                    className="font-mono"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor={`log-encoding-${index}`} className="text-xs">编码</Label>
                  <Input
                    id={`log-encoding-${index}`}
                    value={row.encoding ?? ''}
                    onChange={(event) => onChange(updateRow(value, index, { encoding: event.target.value }))}
                    placeholder="utf-8"
                    className="font-mono"
                  />
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
