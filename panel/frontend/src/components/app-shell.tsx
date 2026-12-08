import { useState } from 'react';
import { NavLink, Outlet, useLocation } from 'react-router-dom';
import {
  Activity,
  Boxes,
  ChevronRight,
  Command,
  Hammer,
  KeyRound,
  Menu,
  Moon,
  Plus,
  RefreshCw,
  Search,
  Sun,
} from 'lucide-react';
import { Button } from '@/components/ui';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui';
import { useTheme } from '@/components/theme-provider';
import { usePanel } from '@/components/panel-provider';
import { useAppUI } from '@/components/app-ui';
import { cn } from '@/lib/utils';

const navigation = [
  { to: '/projects', label: '项目概览', icon: Boxes },
  { to: '/activity', label: '最近活动', icon: Activity },
  { to: '/settings/build', label: '构建环境', icon: Hammer },
  { to: '/settings/keys', label: 'SSH 密钥库', icon: KeyRound },
];

const pageMeta: Record<string, { title: string; description: string }> = {
  '/projects': { title: '项目概览', description: '管理项目、发布版本并跟踪运行状态' },
  '/activity': { title: '最近活动', description: '查看发布、回滚与构建记录' },
  '/settings/build': { title: '构建环境', description: '配置全局 JDK、Maven 与默认构建命令' },
  '/settings/keys': { title: 'SSH 密钥库', description: '登记并复用部署密钥，安全连接目标服务器' },
};

function Brand() {
  return (
    <div className="flex items-center gap-3 px-2">
      <div className="flex size-9 items-center justify-center rounded-xl bg-gradient-to-br from-indigo-500 to-violet-500 text-white shadow-sm">
        <Boxes className="size-5" strokeWidth={1.8} />
      </div>
      <div className="min-w-0">
        <div className="text-[15px] font-semibold tracking-tight text-foreground">部署面板</div>
        <div className="text-[10px] font-medium uppercase tracking-[0.16em] text-muted-foreground">Deploy workspace</div>
      </div>
    </div>
  );
}

function SidebarContent({ onNavigate }: { onNavigate?: () => void }) {
  const { error, refreshing, lastUpdated } = usePanel();
  const { theme, toggleTheme } = useTheme();
  const { openCommandPalette } = useAppUI();

  return (
    <div className="flex h-full flex-col">
      <div className="flex h-16 items-center border-b border-border px-4">
        <Brand />
      </div>
      <nav className="flex-1 space-y-1 px-3 py-5" aria-label="主导航">
        <div className="px-3 pb-2 text-[10px] font-semibold uppercase tracking-[0.14em] text-muted-foreground">工作区</div>
        {navigation.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.to}
              to={item.to}
              onClick={onNavigate}
              className={({ isActive }) => cn(
                'group flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-colors',
                isActive
                  ? 'bg-sidebar-active text-sidebar-active-foreground'
                  : 'text-sidebar-foreground hover:bg-muted hover:text-foreground',
              )}
            >
              {({ isActive }) => (
                <>
                  <Icon className={cn('size-4', isActive ? 'text-primary' : 'text-muted-foreground group-hover:text-foreground')} />
                  <span>{item.label}</span>
                  {isActive && <ChevronRight className="ml-auto size-3.5 opacity-60" />}
                </>
              )}
            </NavLink>
          );
        })}
      </nav>
      <div className="space-y-3 border-t border-border p-3">
        <button
          type="button"
          onClick={openCommandPalette}
          className="flex w-full items-center gap-3 rounded-lg border border-border bg-background px-3 py-2.5 text-left text-sm text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          <Command className="size-4" />
          <span>命令面板</span>
          <kbd className="ml-auto rounded border border-border bg-muted px-1.5 py-0.5 font-mono text-[10px]">Ctrl K</kbd>
        </button>
        <div className="rounded-xl border border-border bg-background p-3">
          <div className="flex items-center gap-2 text-xs font-medium text-foreground">
            <span className={cn('size-1.5 rounded-full', error ? 'bg-destructive' : refreshing ? 'bg-warning pulse-soft' : 'bg-success')} />
            {error ? '连接异常' : refreshing ? '正在同步' : '服务连接正常'}
          </div>
          <p className="mt-1 text-[11px] text-muted-foreground">
            {lastUpdated ? `更新于 ${lastUpdated.toLocaleTimeString('zh-CN', { hour12: false })}` : '等待首次同步'}
          </p>
        </div>
        <button
          type="button"
          onClick={toggleTheme}
          className="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-sm text-sidebar-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          {theme === 'dark' ? <Sun className="size-4" /> : <Moon className="size-4" />}
          {theme === 'dark' ? '切换浅色' : '切换深色'}
        </button>
      </div>
    </div>
  );
}

function MobileSidebar({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent showCloseButton={false} size="full" className="inset-y-0 left-0 top-0 h-dvh w-[280px] max-w-[280px] translate-x-0 translate-y-0 rounded-none border-y-0 border-l-0 border-r p-0 sm:max-w-[280px]">
        <DialogTitle className="sr-only">导航菜单</DialogTitle>
        <SidebarContent onNavigate={() => onOpenChange(false)} />
      </DialogContent>
    </Dialog>
  );
}

export function AppShell() {
  const [mobileOpen, setMobileOpen] = useState(false);
  const location = useLocation();
  const { refreshing, refreshAll } = usePanel();
  const { openProject, openCommandPalette } = useAppUI();
  const meta = pageMeta[location.pathname] || pageMeta['/projects'];

  return (
    <div className="min-h-screen bg-background text-foreground">
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-[232px] border-r border-border bg-sidebar lg:block">
        <SidebarContent />
      </aside>
      <MobileSidebar open={mobileOpen} onOpenChange={setMobileOpen} />

      <div className="lg:pl-[232px]">
        <header className="sticky top-0 z-20 flex h-16 items-center gap-3 border-b border-border bg-background/85 px-4 backdrop-blur-xl sm:px-6 lg:px-8">
          <Button variant="ghost" size="icon" className="lg:hidden" onClick={() => setMobileOpen(true)} aria-label="打开导航">
            <Menu className="size-5" />
          </Button>
          <div className="min-w-0 flex-1">
            <div className="truncate text-sm font-semibold text-foreground">{meta.title}</div>
            <div className="hidden truncate text-xs text-muted-foreground sm:block">{meta.description}</div>
          </div>
          <button
            type="button"
            onClick={openCommandPalette}
            className="hidden h-9 w-[220px] items-center gap-2 rounded-lg border border-border bg-card px-3 text-left text-xs text-muted-foreground transition-colors hover:bg-muted md:flex"
          >
            <Search className="size-3.5" />
            <span className="flex-1">搜索项目或命令…</span>
            <kbd className="rounded border border-border bg-muted px-1.5 py-0.5 font-mono text-[10px]">Ctrl K</kbd>
          </button>
          <Button variant="ghost" size="icon" onClick={openCommandPalette} aria-label="搜索" className="md:hidden">
            <Search className="size-4" />
          </Button>
          <Button
            variant="ghost"
            size="icon"
            onClick={() => void refreshAll()}
            disabled={refreshing}
            aria-label="刷新状态"
            title="刷新状态"
          >
            <RefreshCw className={cn('size-4', refreshing && 'animate-spin')} />
          </Button>
          <Button size="sm" onClick={() => openProject(null)} className="gap-1.5">
            <Plus className="size-4" />
            <span className="hidden sm:inline">新建项目</span>
          </Button>
        </header>

        <main className="mx-auto w-full max-w-[1500px] px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
