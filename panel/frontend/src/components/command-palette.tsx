import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Activity,
  Boxes,
  Hammer,
  KeyRound,
  Moon,
  Play,
  Plus,
  RefreshCw,
  Search,
  ScrollText,
  Sun,
} from 'lucide-react';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui';
import { usePanel } from '@/components/panel-provider';
import { useAppUI } from '@/components/app-ui';
import { useTheme } from '@/components/theme-provider';
import { cn } from '@/lib/utils';

type CommandItem = {
  id: string;
  label: string;
  group: string;
  icon: ReactNode;
  run: () => void;
};

export function CommandPalette({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const { projects, refreshAll, refreshing, runProjectAction } = usePanel();
  const { openProject, openRollback, openDiagnose } = useAppUI();
  const { theme, toggleTheme } = useTheme();
  const navigate = useNavigate();

  useEffect(() => {
    if (open) {
      setQuery('');
      setActiveIndex(0);
    }
  }, [open]);

  const items = useMemo<CommandItem[]>(() => {
    const commands: CommandItem[] = [
      { id: 'new-project', label: '新建项目', group: '操作', icon: <Plus className="size-4" />, run: () => openProject(null) },
      { id: 'refresh', label: '刷新全部状态', group: '操作', icon: <RefreshCw className={cn('size-4', refreshing && 'animate-spin')} />, run: () => void refreshAll() },
      { id: 'theme', label: theme === 'dark' ? '切换到浅色主题' : '切换到深色主题', group: '系统', icon: theme === 'dark' ? <Sun className="size-4" /> : <Moon className="size-4" />, run: toggleTheme },
      { id: 'projects', label: '打开项目概览', group: '导航', icon: <Boxes className="size-4" />, run: () => navigate('/projects') },
      { id: 'activity', label: '打开最近活动', group: '导航', icon: <Activity className="size-4" />, run: () => navigate('/activity') },
      { id: 'build', label: '打开构建环境', group: '导航', icon: <Hammer className="size-4" />, run: () => navigate('/settings/build') },
      { id: 'keys', label: '打开 SSH 密钥库', group: '导航', icon: <KeyRound className="size-4" />, run: () => navigate('/settings/keys') },
    ];
    const projectCommands = projects.flatMap<CommandItem>((project) => [
      {
        id: `deploy-${project.id}`,
        label: `发布 · ${project.name || project.id}`,
        group: '项目',
        icon: <Play className="size-4" />,
        run: () => void runProjectAction(project, 'deploy'),
      },
      {
        id: `rollback-${project.id}`,
        label: `回滚 · ${project.name || project.id}`,
        group: '项目',
        icon: <RefreshCw className="size-4" />,
        run: () => openRollback(project),
      },
      {
        id: `logs-${project.id}`,
        label: `查看日志 · ${project.name || project.id}`,
        group: '项目',
        icon: <ScrollText className="size-4" />,
        run: () => {
          const host = project.hosts?.[0] || '';
          navigate(host ? `/logs?project=${encodeURIComponent(project.id)}&host=${encodeURIComponent(host)}` : `/logs?project=${encodeURIComponent(project.id)}`);
        },
      },
      {
        id: `diagnose-${project.id}`,
        label: `性能诊断 · ${project.name || project.id}`,
        group: '项目',
        icon: <Activity className="size-4" />,
        run: () => openDiagnose(project),
      },
    ]);
    const keyword = query.trim().toLowerCase();
    return [...commands, ...projectCommands].filter((item) => !keyword || `${item.label} ${item.group}`.toLowerCase().includes(keyword));
  }, [projects, query, theme, refreshing, openProject, refreshAll, toggleTheme, navigate, runProjectAction, openRollback, openDiagnose]);

  useEffect(() => setActiveIndex(0), [query]);

  function run(item: CommandItem | undefined) {
    if (!item) return;
    onOpenChange(false);
    item.run();
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="lg" showCloseButton={false} className="gap-0 overflow-hidden p-0" data-command-palette>
        <DialogTitle className="sr-only">命令面板</DialogTitle>
        <div className="flex items-center gap-3 border-b border-border px-4">
          <Search className="size-4 text-muted-foreground" />
          <input
            autoFocus
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'ArrowDown') {
                event.preventDefault();
                setActiveIndex((index) => Math.min(items.length - 1, index + 1));
              } else if (event.key === 'ArrowUp') {
                event.preventDefault();
                setActiveIndex((index) => Math.max(0, index - 1));
              } else if (event.key === 'Enter') {
                event.preventDefault();
                run(items[activeIndex]);
              }
            }}
            placeholder="搜索项目或输入命令…"
            className="h-14 flex-1 border-0 bg-transparent text-sm outline-none ring-0 placeholder:text-muted-foreground focus-visible:ring-0"
          />
          <kbd className="rounded border border-border bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">ESC</kbd>
        </div>
        <div className="scrollbar-thin max-h-[420px] overflow-y-auto p-2">
          {items.length === 0 ? (
            <div className="px-4 py-12 text-center text-sm text-muted-foreground">没有匹配的项目或命令</div>
          ) : (
            items.map((item, index) => (
              <button
                key={item.id}
                type="button"
                onMouseEnter={() => setActiveIndex(index)}
                onClick={() => run(item)}
                className={cn(
                  'flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left text-sm transition-colors',
                  index === activeIndex ? 'bg-accent text-accent-foreground' : 'text-foreground hover:bg-muted',
                )}
              >
                <span className={cn('flex size-7 items-center justify-center rounded-md border', index === activeIndex ? 'border-primary/20 bg-background text-primary' : 'border-border bg-muted text-muted-foreground')}>{item.icon}</span>
                <span className="flex-1">{item.label}</span>
                <span className="text-[10px] text-muted-foreground">{item.group}</span>
              </button>
            ))
          )}
        </div>
        <div className="flex items-center gap-4 border-t border-border bg-muted/40 px-4 py-2 text-[10px] text-muted-foreground">
          <span>↑↓ 选择</span><span>↵ 执行</span><span>Ctrl K 打开 / 关闭</span>
        </div>
      </DialogContent>
    </Dialog>
  );
}
