import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import {
  AlertCircle,
  FileText,
  FolderCog,
  Hammer,
  KeyRound,
  Link2,
  Save,
  Server,
  SlidersHorizontal,
  Trash2,
} from 'lucide-react';
import { toast } from 'sonner';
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
  Select,
  Spinner,
  Switch,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from '@/components/ui';
import { usePanel } from '@/components/panel-provider';
import { LogSourcesEditor } from '@/components/log-sources-editor';
import { DEPLOY_MODES, HEALTH_METHOD_OPTIONS, TRANSPORT_MODES } from '@/lib/constants';
import { defaultLogSources } from '@/lib/log-utils';
import type { DeployMode, LogSourceConfig, PanelDefaults, Project, ProjectInput, Transport } from '@/lib/types';
import { cn } from '@/lib/utils';

export interface ProjectDialogProps {
  project?: Project | null;
  open: boolean;
  onOpenChange(open: boolean): void;
}

type ProjectFormState = {
  id: string;
  name: string;
  workdir: string;
  build_cmd: string;
  artifact: string;
  exec: string;
  exec_start: string;
  service_script: string;
  service_start: string;
  service_stop: string;
  java_home: string;
  maven_home: string;
  deploy_mode: DeployMode;
  tomcat_home: string;
  context_path: string;
  war_name: string;
  deploy_as: string;
  hosts: string;
  remote_root: string;
  transport: Transport;
  ssh_user: string;
  ssh_port: string;
  ssh_key: string;
  ssh_key_ref: string;
  port: string;
  health_enabled: boolean;
  health_url: string;
  health_method: string;
  health_cmd: string;
  health_port: string;
  health_process: string;
  health_gate: boolean;
  keep_releases: string;
  health_retries: string;
  log_sources: LogSourceConfig[];
};

const emptyForm: ProjectFormState = {
  id: '',
  name: '',
  workdir: '',
  build_cmd: '',
  artifact: '',
  exec: '',
  exec_start: '',
  service_script: '',
  service_start: 'start',
  service_stop: 'stop',
  java_home: '',
  maven_home: '',
  deploy_mode: 'service',
  tomcat_home: '',
  context_path: '',
  war_name: '',
  deploy_as: '',
  hosts: '',
  remote_root: '',
  transport: 'ssh',
  ssh_user: '',
  ssh_port: '',
  ssh_key: '',
  ssh_key_ref: '',
  port: '',
  health_enabled: true,
  health_url: '',
  health_method: 'http',
  health_cmd: '',
  health_port: '',
  health_process: '',
  health_gate: true,
  keep_releases: '',
  health_retries: '',
  log_sources: [],
};

function text(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return '';
  return String(value);
}

function splitList(value: string): string[] {
  return value.split(',').map((item) => item.trim()).filter(Boolean);
}

function parseNumber(value: string): number {
  const parsed = Number.parseInt(value, 10);
  return Number.isFinite(parsed) ? parsed : 0;
}

function normalizeTomcatHome(value: string): string {
  return value
    .trim()
    .replace(/\\/g, '/')
    .replace(/\/+$/, '')
    .replace(/\/webapps$/i, '');
}

function tomcatHomeFromProject(project: Project | null | undefined): string {
  const direct = normalizeTomcatHome(project?.tomcat_home ?? '');
  if (direct) return direct;
  const webapps = (project?.tomcat_webapps ?? '').trim().replace(/\\/g, '/').replace(/\/+$/, '');
  return /\/webapps$/i.test(webapps) ? webapps.slice(0, -'/webapps'.length) : '';
}

/**
 * Tomcat 的部署目录默认就是 Tomcat 根目录本身（app/ bak/ bin/ temp/ 直接落在其下）。
 * 老配置里多存了一层 <home>/deploy，导入表单时按「未自定义」处理，
 * 保存后回到默认值 —— 否则这层目录会一直跟着配置走。
 */
function isDefaultDeployRoot(tomcatHome: string, remoteRoot: string): boolean {
  const root = (remoteRoot || '').trim().replace(/\\/g, '/').replace(/\/+$/, '');
  if (!root || !tomcatHome) return !root;
  if (root === tomcatHome) return true;
  return root === `${tomcatHome}/deploy`;
}

function createForm(project: Project | null | undefined, defaults: PanelDefaults): ProjectFormState {
  if (!project) {
    return {
      ...emptyForm,
      ssh_user: defaults.ssh_user || 'deployer',
      ssh_port: text(defaults.ssh_port ?? 22),
      keep_releases: text(defaults.keep_releases ?? 5),
      health_retries: text(defaults.health_retries ?? 30),
    };
  }

  const tomcatHome = tomcatHomeFromProject(project);
  const isTomcat = project.deploy_mode === 'tomcat';
  return {
    id: project.id,
    name: project.name || '',
    workdir: project.workdir,
    build_cmd: project.build_cmd || '',
    artifact: project.artifact,
    exec: (project.exec || []).join(', '),
    exec_start: project.exec_start || '',
    service_script: project.service_script || '',
    service_start: project.service_start || 'start',
    service_stop: project.service_stop || 'stop',
    java_home: project.java_home || '',
    maven_home: project.maven_home || '',
    deploy_mode: project.deploy_mode || 'service',
    tomcat_home: tomcatHome,
    context_path: project.context_path || '',
    war_name: project.war_name || '',
    deploy_as: project.deploy_as || '',
    hosts: (project.hosts || []).join(', '),
    // 默认部署目录（Tomcat 根目录本身）= 留空交给后端推导，不在表单里钉死一个路径
    remote_root: isTomcat && isDefaultDeployRoot(tomcatHome, project.remote_root || '')
      ? ''
      : project.remote_root || '',
    transport: project.transport || 'ssh',
    ssh_user: project.ssh_user || '',
    ssh_port: text(project.ssh_port),
    ssh_key: project.ssh_key || '',
    ssh_key_ref: project.ssh_key_ref || '',
    port: project.port ? text(project.port) : '',
    health_enabled: project.health_enabled !== false,
    health_url: project.health_url || '',
    health_method: project.health_method || 'http',
    health_cmd: project.health_cmd || '',
    health_port: project.health_port ? text(project.health_port) : '',
    health_process: project.health_process || '',
    health_gate: project.health_gate !== false,
    keep_releases: text(project.keep_releases),
    health_retries: text(project.health_retries),
    // null/undefined = 还没配置，按项目 id 展示默认两行；显式 [] 表示用户不要日志源
    log_sources: Array.isArray(project.log_sources)
      ? project.log_sources.map((row) => ({ ...row }))
      : defaultLogSources(project.id),
  };
}

function deriveTomcat(form: ProjectFormState, remoteRootTouched: boolean): ProjectFormState {
  // 没手工改过部署目录就保持留空：后端把 Tomcat 模式的部署目录推导成 Tomcat 根目录，
  // 这样老配置里的 <home>/deploy 会自动变回默认值，而不是被表单原样带回来。
  return { ...form, remote_root: remoteRootTouched ? form.remote_root : '' };
}

type FieldProps = {
  id: string;
  label: string;
  hint?: ReactNode;
  required?: boolean;
  className?: string;
  children: ReactNode;
};

function Field({ id, label, hint, required, className, children }: FieldProps) {
  return (
    <div className={cn('min-w-0 space-y-2', className)}>
      <div className="flex items-center gap-1.5">
        <Label htmlFor={id} className="text-[13px]">{label}</Label>
        {required ? <span className="text-destructive" aria-hidden="true">*</span> : null}
      </div>
      {children}
      {hint ? <p className="break-words text-xs leading-relaxed text-muted-foreground">{hint}</p> : null}
    </div>
  );
}

type FormSectionProps = {
  title: string;
  description?: string;
  children: ReactNode;
};

function FormSection({ title, description, children }: FormSectionProps) {
  return (
    <section className="space-y-4">
      <div className="space-y-1">
        <h3 className="text-sm font-semibold text-foreground">{title}</h3>
        {description ? <p className="text-xs leading-relaxed text-muted-foreground">{description}</p> : null}
      </div>
      {children}
    </section>
  );
}

export function ProjectDialog({ project, open, onOpenChange }: ProjectDialogProps) {
  const { config, keys, saveProject, removeProject } = usePanel();
  const [form, setForm] = useState<ProjectFormState>(() => createForm(project, config.defaults));
  const [activeTab, setActiveTab] = useState('basic');
  // 只有「真的自定义过」部署目录才算 touched；默认值/老配置的 <home>/deploy 都交给后端推导
  const [remoteRootTouched, setRemoteRootTouched] = useState(
    Boolean(project?.deploy_mode === 'tomcat'
      ? !isDefaultDeployRoot(tomcatHomeFromProject(project), project?.remote_root || '')
      : project?.remote_root),
  );
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState('');
  const [logSourcesTouched, setLogSourcesTouched] = useState(false);
  const isEditing = Boolean(project);
  const isTomcat = form.deploy_mode === 'tomcat';
  const selectedKey = keys.find((key) => key.id === form.ssh_key_ref);
  const missingSelectedKey = Boolean(form.ssh_key_ref && !selectedKey);

  useEffect(() => {
    if (!open) return;
    setForm(createForm(project, config.defaults));
    setRemoteRootTouched(
      Boolean(project?.deploy_mode === 'tomcat'
        ? !isDefaultDeployRoot(tomcatHomeFromProject(project), project?.remote_root || '')
        : project?.remote_root),
    );
    setLogSourcesTouched(Boolean(project));
    setActiveTab('basic');
    setError('');
  }, [open, project, config.defaults]);

  function updateField<K extends keyof ProjectFormState>(key: K, value: ProjectFormState[K]) {
    setForm((current) => ({ ...current, [key]: value }));
  }

  function updateTomcatHome(value: string) {
    setForm((current) => deriveTomcat({ ...current, tomcat_home: value }, remoteRootTouched));
  }

  function updateDeployMode(value: DeployMode) {
    setForm((current) => value === 'tomcat'
      ? deriveTomcat({ ...current, deploy_mode: value }, remoteRootTouched)
      : { ...current, deploy_mode: value });
  }

  function buildPayload(): ProjectInput {
    const id = form.id.trim();
    const tomcatHome = normalizeTomcatHome(form.tomcat_home);
    return {
      ...(project ?? {}),
      id,
      name: form.name.trim() || id,
      workdir: form.workdir.trim(),
      build_cmd: form.build_cmd.trim(),
      artifact: form.artifact.trim(),
      exec: splitList(form.exec),
      exec_start: isTomcat ? '' : form.exec_start.trim(),
      service_script: form.service_script.trim(),
      service_start: form.service_start.trim() || 'start',
      service_stop: form.service_stop.trim() || 'stop',
      java_home: form.java_home.trim(),
      maven_home: form.maven_home.trim(),
      deploy_mode: form.deploy_mode,
      tomcat_home: tomcatHome,
      tomcat_webapps: isTomcat && tomcatHome ? `${tomcatHome}/webapps` : '',
      context_path: form.context_path.trim(),
      war_name: form.war_name.trim(),
      deploy_as: form.deploy_as.trim(),
      hosts: splitList(form.hosts),
      remote_root: form.remote_root.trim(),
      transport: form.transport,
      ssh_user: form.ssh_user.trim(),
      ssh_port: parseNumber(form.ssh_port),
      ssh_key: form.ssh_key.trim(),
      ssh_key_ref: form.ssh_key_ref,
      port: parseNumber(form.port),
      health_enabled: form.health_enabled,
      health_url: form.health_url.trim(),
      health_method: form.health_method || 'http',
      health_cmd: form.health_cmd.trim(),
      health_port: parseNumber(form.health_port),
      health_process: form.health_process.trim(),
      health_gate: form.health_gate,
      keep_releases: parseNumber(form.keep_releases),
      health_retries: parseNumber(form.health_retries),
      // 新项目没动过日志源就不传，后端按项目 ID 自动推导；老项目/清空过则原样提交
      log_sources: (logSourcesTouched || form.log_sources.length > 0)
        ? form.log_sources
          .map((row) => ({
            id: row.id.trim(),
            name: (row.name ?? '').trim(),
            path: row.path.trim(),
            history_dir: (row.history_dir ?? '').trim(),
            history_glob: (row.history_glob ?? '').trim(),
            encoding: (row.encoding ?? '').trim() || 'utf-8',
          }))
          .filter((row) => row.path)
        : undefined,
    };
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving || deleting) return;
    setSaving(true);
    setError('');
    try {
      await saveProject(buildPayload());
      toast.success(isEditing ? '项目已保存' : '项目已创建');
      onOpenChange(false);
    } catch (submitError) {
      const message = submitError instanceof Error ? submitError.message : String(submitError);
      setError(message);
      toast.error('保存失败：' + message);
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete() {
    if (!project || deleting || saving) return;
    const confirmed = window.confirm(`确定删除项目 ${project.id}？只删除面板配置，不会动服务器上的文件。`);
    if (!confirmed) return;
    setDeleting(true);
    setError('');
    try {
      await removeProject(project.id);
      toast.success('项目已删除');
      onOpenChange(false);
    } catch (deleteError) {
      const message = deleteError instanceof Error ? deleteError.message : String(deleteError);
      setError(message);
      toast.error('删除失败：' + message);
    } finally {
      setDeleting(false);
    }
  }

  const derivedWebapps = isTomcat && normalizeTomcatHome(form.tomcat_home)
    ? `${normalizeTomcatHome(form.tomcat_home)}/webapps`
    : '';
  const derivedDeployRoot = isTomcat && normalizeTomcatHome(form.tomcat_home)
    ? normalizeTomcatHome(form.tomcat_home)
    : '';
  const defaultRemoteRoot = `${(config.defaults.remote_base || '/opt/apps').replace(/\/+$/, '')}/${form.id || 'project'}`;
  const busy = saving || deleting;

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!busy) onOpenChange(nextOpen);
      }}
    >
      <DialogContent
        size="xl"
        showCloseButton={!busy}
        className="flex max-h-[calc(100dvh_-_1rem)] flex-col gap-0 overflow-hidden rounded-xl p-0 sm:max-h-[calc(100dvh_-_2rem)] sm:max-w-3xl"
        onEscapeKeyDown={(event) => {
          if (busy) event.preventDefault();
        }}
      >
        <DialogHeader className="shrink-0 border-b border-border px-4 py-4 pr-12 text-left sm:px-6 sm:py-5">
          <div className="flex flex-wrap items-center gap-2">
            <DialogTitle>{isEditing ? '编辑项目' : '新建项目'}</DialogTitle>
            {isEditing ? <Badge variant="secondary" className="font-mono">{project?.id}</Badge> : null}
          </div>
          <DialogDescription>
            {isEditing
              ? `正在配置 ${project?.name || project?.id}，保存后会立即更新面板配置。`
              : '配置构建方式与目标服务器，创建后即可发布项目。'}
          </DialogDescription>
        </DialogHeader>

        <form className="flex min-h-0 flex-1 flex-col" onSubmit={(event) => void handleSubmit(event)}>
          <input
            type="hidden"
            name="tomcat_webapps"
            value={isTomcat && normalizeTomcatHome(form.tomcat_home) ? `${normalizeTomcatHome(form.tomcat_home)}/webapps` : ''}
          />
          <Tabs value={activeTab} onValueChange={setActiveTab} className="flex min-h-0 flex-1 flex-col gap-0">
            <TabsList className="mx-4 grid w-auto shrink-0 grid-cols-5 sm:mx-6" aria-label="项目配置分类">
              <TabsTrigger value="basic" className="px-1.5 text-xs sm:px-3 sm:text-sm"><FolderCog className="hidden sm:block" aria-hidden="true" />基础</TabsTrigger>
              <TabsTrigger value="build" className="px-1.5 text-xs sm:px-3 sm:text-sm"><Hammer className="hidden sm:block" aria-hidden="true" />构建</TabsTrigger>
              <TabsTrigger value="server" className="px-1.5 text-xs sm:px-3 sm:text-sm"><Server className="hidden sm:block" aria-hidden="true" />服务器</TabsTrigger>
              <TabsTrigger value="logs" className="px-1.5 text-xs sm:px-3 sm:text-sm"><FileText className="hidden sm:block" aria-hidden="true" />日志</TabsTrigger>
              <TabsTrigger value="advanced" className="px-1.5 text-xs sm:px-3 sm:text-sm"><SlidersHorizontal className="hidden sm:block" aria-hidden="true" />高级</TabsTrigger>
            </TabsList>

            <TabsContent value="basic" className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6 sm:py-6">
              <div className="space-y-6">
                <FormSection title="项目标识" description="项目 ID 会用作默认服务名和远端目录名，创建后不可修改。">
                  <div className="grid gap-4 sm:grid-cols-2">
                    <Field id="project-id" label="项目 ID" required hint="小写字母开头，可含小写字母、数字和短横线，长度 2–31。">
                      <Input
                        id="project-id"
                        name="id"
                        value={form.id}
                        onChange={(event) => updateField('id', event.target.value)}
                        placeholder="order-service"
                        pattern="[a-z][a-z0-9-]{1,30}"
                        title="小写字母开头，可含小写字母、数字和短横线"
                        autoCapitalize="none"
                        autoCorrect="off"
                        spellCheck={false}
                        readOnly={isEditing}
                        required
                        className="font-mono"
                      />
                    </Field>
                    <Field id="project-name" label="显示名称" hint="留空时使用项目 ID。">
                      <Input
                        id="project-name"
                        name="name"
                        value={form.name}
                        onChange={(event) => updateField('name', event.target.value)}
                        placeholder="订单服务"
                      />
                    </Field>
                  </div>
                </FormSection>

                <FormSection title="本地代码" description="构建命令会在这个目录下执行。">
                  <Field id="project-workdir" label="本地代码目录" required hint="例如 D:/work/order-service 或 /srv/order-service。">
                    <Input
                      id="project-workdir"
                      name="workdir"
                      value={form.workdir}
                      onChange={(event) => updateField('workdir', event.target.value)}
                      placeholder="D:/work/order-service"
                      autoCapitalize="none"
                      autoCorrect="off"
                      spellCheck={false}
                      required
                      className="font-mono"
                    />
                  </Field>
                </FormSection>

                <div className="rounded-xl border border-border bg-muted/30 p-4 text-xs leading-relaxed text-muted-foreground">
                  <div className="flex items-center gap-2 font-medium text-foreground"><Link2 className="size-4" aria-hidden="true" />配置关联</div>
                  <p className="mt-1.5">构建产物、部署模式与服务器配置彼此独立。Tomcat 模式只需填写 Tomcat 目录，webapps 与部署目录会自动推导。</p>
                </div>
              </div>
            </TabsContent>

            <TabsContent value="build" className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6 sm:py-6">
              <div className="space-y-6">
                <FormSection title="构建产物" description="产物路径可以是目录、具体文件或通配符。">
                  <div className="grid gap-4 sm:grid-cols-2">
                    <Field id="project-artifact" label="构建产物路径" required hint="填目录即可自动挑选最新产物，也可写 target/*.war。">
                      <Input
                        id="project-artifact"
                        name="artifact"
                        value={form.artifact}
                        onChange={(event) => updateField('artifact', event.target.value)}
                        placeholder={isTomcat ? 'target（自动挑最新 war）' : 'target（自动挑最新产物）'}
                        autoCapitalize="none"
                        autoCorrect="off"
                        spellCheck={false}
                        required
                        className="font-mono"
                      />
                    </Field>
                    <Field id="project-exec" label="可执行文件" hint="相对产物目录的 glob，多项用逗号分隔；匹配项打包时带 0755。">
                      <Input
                        id="project-exec"
                        name="exec"
                        value={form.exec}
                        onChange={(event) => updateField('exec', event.target.value)}
                        placeholder="program.sh,bin/*"
                        autoCapitalize="none"
                        autoCorrect="off"
                        spellCheck={false}
                        className="font-mono"
                      />
                    </Field>
                    <Field id="project-build-cmd" label="构建命令" className="sm:col-span-2" hint="留空继承面板「构建环境」中的默认命令；全局也未配置时直接使用已有产物。">
                      <Input
                        id="project-build-cmd"
                        name="build_cmd"
                        value={form.build_cmd}
                        onChange={(event) => updateField('build_cmd', event.target.value)}
                        placeholder="mvn clean package -DskipTests"
                        autoCapitalize="none"
                        autoCorrect="off"
                        spellCheck={false}
                        className="font-mono"
                      />
                    </Field>
                  </div>
                </FormSection>

                <FormSection title="部署模式" description="service 模式解压后执行启动脚本；Tomcat 模式将 WAR 交付外部 Tomcat 管理。">
                  <div className="grid gap-4 sm:grid-cols-2">
                    <Field id="project-deploy-mode" label="部署模式" required>
                      <Select
                        id="project-deploy-mode"
                        name="deploy_mode"
                        value={form.deploy_mode}
                        onChange={(event) => updateDeployMode(event.target.value as DeployMode)}
                      >
                        {DEPLOY_MODES.map((mode) => <option key={mode.value} value={mode.value}>{mode.label}</option>)}
                      </Select>
                    </Field>
                    {!isTomcat ? (
                      <>
                        <Field id="project-service-script" label="启动脚本" hint="只填脚本名，例如 program.sh；部署前执行 stop，解压后执行 start。">
                          <Input
                            id="project-service-script"
                            name="service_script"
                            value={form.service_script}
                            onChange={(event) => updateField('service_script', event.target.value)}
                            placeholder="program.sh"
                            autoCapitalize="none"
                            autoCorrect="off"
                            spellCheck={false}
                            className="font-mono"
                          />
                        </Field>
                        <Field id="project-service-start" label="启动动作" hint="默认 start。">
                          <Input
                            id="project-service-start"
                            name="service_start"
                            value={form.service_start}
                            onChange={(event) => updateField('service_start', event.target.value)}
                            placeholder="start"
                          />
                        </Field>
                        <Field id="project-service-stop" label="停止动作" hint="默认 stop。">
                          <Input
                            id="project-service-stop"
                            name="service_stop"
                            value={form.service_stop}
                            onChange={(event) => updateField('service_stop', event.target.value)}
                            placeholder="stop"
                          />
                        </Field>
                      </>
                    ) : (
                      <>
                        <Field id="project-tomcat-home" label="Tomcat 目录" required hint="填写 Tomcat 根目录；webapps 与远端部署目录会自动推导。" className="sm:col-span-2">
                          <Input
                            id="project-tomcat-home"
                            name="tomcat_home"
                            value={form.tomcat_home}
                            onChange={(event) => updateTomcatHome(event.target.value)}
                            placeholder="/root/soft/apache-tomcat-9.0.86"
                            autoCapitalize="none"
                            autoCorrect="off"
                            spellCheck={false}
                            required
                            className="font-mono"
                          />
                        </Field>
                        <Field id="project-deploy-as" label="部署文件名" hint="留空默认 ROOT.war，即根路径部署。">
                          <Input
                            id="project-deploy-as"
                            name="deploy_as"
                            value={form.deploy_as}
                            onChange={(event) => updateField('deploy_as', event.target.value)}
                            placeholder="ROOT.war"
                            autoCapitalize="none"
                            autoCorrect="off"
                            spellCheck={false}
                            className="font-mono"
                          />
                        </Field>
                        {derivedWebapps ? (
                          <div className="rounded-xl border border-border bg-muted/30 p-3 text-xs sm:col-span-2">
                            <div className="mb-2 font-medium text-foreground">自动推导</div>
                            <div className="grid gap-1.5 font-mono text-muted-foreground">
                              <p className="break-all">webapps：{derivedWebapps}</p>
                              <p className="break-all">部署目录：{derivedDeployRoot}</p>
                              <p className="break-all">产物 / 备份 / 脚本：{derivedDeployRoot}/app、bak、bin、temp</p>
                            </div>
                          </div>
                        ) : null}
                      </>
                    )}
                  </div>
                </FormSection>

                {!isTomcat && form.service_script.trim() ? (
                  <div className="flex items-start gap-2 rounded-xl border border-border bg-muted/30 p-3 text-xs leading-relaxed text-muted-foreground">
                    <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                    已填写启动脚本，启动命令将被忽略。如需自定义命令，请清空启动脚本或在「高级」中配置。
                  </div>
                ) : null}
              </div>
            </TabsContent>

            <TabsContent value="server" className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6 sm:py-6">
              <div className="space-y-6">
                <FormSection title="目标服务器" description="多个主机会依次部署；本机模式未填写主机时默认使用 localhost。">
                  <div className="grid gap-4 sm:grid-cols-2">
                    <Field id="project-transport" label="传输方式" required>
                      <Select
                        id="project-transport"
                        name="transport"
                        value={form.transport}
                        onChange={(event) => updateField('transport', event.target.value as Transport)}
                      >
                        {TRANSPORT_MODES.map((mode) => <option key={mode.value} value={mode.value}>{mode.label}</option>)}
                      </Select>
                    </Field>
                    <Field id="project-hosts" label="目标服务器" required hint="多个地址用逗号分隔，例如 10.0.2.11,10.0.2.12。">
                      <Input
                        id="project-hosts"
                        name="hosts"
                        value={form.hosts}
                        onChange={(event) => updateField('hosts', event.target.value)}
                        placeholder="10.0.2.11,10.0.2.12"
                        autoCapitalize="none"
                        autoCorrect="off"
                        spellCheck={false}
                        required
                        className="font-mono"
                      />
                    </Field>
                    <Field
                      id="project-remote-root"
                      label="远端部署目录"
                      hint={isTomcat
                        ? `留空 = Tomcat 根目录本身（app/ bak/ bin/ temp/ 直接在根目录下）。默认 ${defaultRemoteRoot}`
                        : `留空默认 ${defaultRemoteRoot}。`}
                    >
                      <Input
                        id="project-remote-root"
                        name="remote_root"
                        value={form.remote_root}
                        onChange={(event) => {
                          setRemoteRootTouched(true);
                          updateField('remote_root', event.target.value);
                        }}
                        placeholder={isTomcat ? normalizeTomcatHome(form.tomcat_home) || defaultRemoteRoot : defaultRemoteRoot}
                        autoCapitalize="none"
                        autoCorrect="off"
                        spellCheck={false}
                        className="font-mono"
                      />
                    </Field>
                    <Field id="project-port" label="服务端口" hint="用于健康检查 URL 展示。">
                      <Input
                        id="project-port"
                        name="port"
                        type="number"
                        min="0"
                        max="65535"
                        value={form.port}
                        onChange={(event) => updateField('port', event.target.value)}
                        placeholder="8081"
                      />
                    </Field>
                  </div>
                </FormSection>

                <FormSection
                  title="发布与健康检查"
                  description="发布/重启之后按这里的方式探一次：通过才算发布成功，不通过自动回滚（可关闭）。非 web 项目用「执行命令 / 端口 / 进程」，不需要 /health 接口。"
                >
                  <div className="flex items-start justify-between gap-4 rounded-lg border border-border bg-muted/40 px-3 py-3">
                    <div className="space-y-1">
                      <Label htmlFor="project-health-enabled" className="text-[13px]">启用健康检查</Label>
                      <p className="text-xs leading-relaxed text-muted-foreground">
                        关掉后不再探测（项目卡片显示「检查已关闭」），发布也不会因为健康检查失败而回滚。不需要探活的项目可以关掉，省掉每次 SSH 探测。
                      </p>
                    </div>
                    <Switch
                      id="project-health-enabled"
                      checked={form.health_enabled}
                      onCheckedChange={(checked) => updateField('health_enabled', checked)}
                    />
                  </div>

                  <div className="grid gap-4 sm:grid-cols-2">
                    {form.health_enabled ? (
                      <>
                        <Field
                          id="project-health-method"
                          label="健康检查方式"
                          hint={HEALTH_METHOD_OPTIONS.find((option) => option.value === form.health_method)?.hint}
                        >
                          <Select
                            id="project-health-method"
                            name="health_method"
                            value={form.health_method}
                            onChange={(event) => updateField('health_method', event.target.value)}
                          >
                            {HEALTH_METHOD_OPTIONS.map((option) => (
                              <option key={option.value} value={option.value}>{option.label}</option>
                            ))}
                          </Select>
                        </Field>
                        {form.health_method === 'http' && (
                          <Field id="project-health-url" label="健康检查 URL" hint="任意返回 2xx / 3xx 的地址。">
                            <Input
                              id="project-health-url"
                              name="health_url"
                              value={form.health_url}
                              onChange={(event) => updateField('health_url', event.target.value)}
                              placeholder="http://127.0.0.1:8081/health"
                              autoCapitalize="none"
                              autoCorrect="off"
                              spellCheck={false}
                              className="font-mono"
                            />
                          </Field>
                        )}
                        {form.health_method === 'cmd' && (
                          <Field
                            id="project-health-cmd"
                            label="健康检查命令"
                            className="sm:col-span-2"
                            hint="在服务器产物目录（app/）里执行；退出码 0 视为健康。例：pgrep -f statistic-jar-with-dependencies.jar"
                          >
                            <Input
                              id="project-health-cmd"
                              name="health_cmd"
                              value={form.health_cmd}
                              onChange={(event) => updateField('health_cmd', event.target.value)}
                              placeholder="pgrep -f my-worker.jar"
                              autoCapitalize="none"
                              autoCorrect="off"
                              spellCheck={false}
                              className="font-mono"
                            />
                          </Field>
                        )}
                        {form.health_method === 'port' && (
                          <Field id="project-health-port" label="检查端口" hint="留空 = 用上面的「服务端口」；TCP 能连上就算健康。">
                            <Input
                              id="project-health-port"
                              name="health_port"
                              type="number"
                              min="0"
                              max="65535"
                              value={form.health_port}
                              onChange={(event) => updateField('health_port', event.target.value)}
                              placeholder={form.port || '8081'}
                            />
                          </Field>
                        )}
                        {form.health_method === 'process' && (
                          <Field
                            id="project-health-process"
                            label="进程关键字"
                            className="sm:col-span-2"
                            hint="用 pgrep -f 匹配命令行（子串匹配）。例：my-worker.jar、/opt/app/my-binary"
                          >
                            <Input
                              id="project-health-process"
                              name="health_process"
                              value={form.health_process}
                              onChange={(event) => updateField('health_process', event.target.value)}
                              placeholder="my-worker.jar"
                              autoCapitalize="none"
                              autoCorrect="off"
                              spellCheck={false}
                              className="font-mono"
                            />
                          </Field>
                        )}
                        <Field id="project-health-retries" label="健康检查重试" hint="重试次数，间隔使用全局默认值。">
                          <Input
                            id="project-health-retries"
                            name="health_retries"
                            type="number"
                            min="0"
                            value={form.health_retries}
                            onChange={(event) => updateField('health_retries', event.target.value)}
                            placeholder="30"
                          />
                        </Field>
                      </>
                    ) : (
                      <p className="rounded-lg border border-dashed border-border px-3 py-2 text-xs leading-relaxed text-muted-foreground sm:col-span-2">
                        健康检查已关闭：发布只按启动脚本退出码判断，不再探活、不再自动回滚。
                      </p>
                    )}
                    <Field id="project-keep-releases" label="保留版本数" hint="服务器端保留的历史备份数量。">
                      <Input
                        id="project-keep-releases"
                        name="keep_releases"
                        type="number"
                        min="0"
                        value={form.keep_releases}
                        onChange={(event) => updateField('keep_releases', event.target.value)}
                        placeholder="5"
                      />
                    </Field>
                    {form.health_enabled && (
                      <div className="flex items-start justify-between gap-4 rounded-lg border border-border bg-muted/40 px-3 py-3 sm:col-span-2">
                        <div className="space-y-1">
                          <Label htmlFor="project-health-gate" className="text-[13px]">健康检查不通过就自动回滚</Label>
                          <p className="text-xs leading-relaxed text-muted-foreground">
                            关掉后只把结果写进发布日志，发布仍按启动脚本退出码算成功。
                          </p>
                        </div>
                        <Switch
                          id="project-health-gate"
                          checked={form.health_gate}
                          onCheckedChange={(checked) => updateField('health_gate', checked)}
                        />
                      </div>
                    )}
                  </div>
                </FormSection>

                <FormSection title="服务器凭据" description="引用密钥库后，用户、端口和私钥路径以密钥库配置为准。">
                  <div className="grid gap-4 sm:grid-cols-2">
                    <Field id="project-key-ref" label="使用密钥库中的密钥" className="sm:col-span-2" hint="选择一个已登记密钥即可复用；留空则使用下方手填配置。">
                      <Select
                        id="project-key-ref"
                        name="ssh_key_ref"
                        value={form.ssh_key_ref}
                        onChange={(event) => updateField('ssh_key_ref', event.target.value)}
                      >
                        <option value="">（不使用，下面手填）</option>
                        {missingSelectedKey ? <option value={form.ssh_key_ref}>已保存的密钥（{form.ssh_key_ref}，当前不可用）</option> : null}
                        {keys.map((key) => (
                          <option key={key.id} value={key.id}>
                            {key.name || key.id} · {key.user || '默认用户'}{key.port ? `:${key.port}` : ''} · {key.path}
                          </option>
                        ))}
                      </Select>
                    </Field>
                    <Field id="project-ssh-user" label="SSH 用户" hint={selectedKey ? `由密钥库提供：${selectedKey.user || '默认用户'}` : 'SSH 登录用户名。'}>
                      <Input
                        id="project-ssh-user"
                        name="ssh_user"
                        value={form.ssh_user}
                        onChange={(event) => updateField('ssh_user', event.target.value)}
                        placeholder="deployer"
                        disabled={Boolean(form.ssh_key_ref)}
                        autoCapitalize="none"
                        autoCorrect="off"
                        spellCheck={false}
                      />
                    </Field>
                    <Field id="project-ssh-port" label="SSH 端口" hint={selectedKey ? `由密钥库提供：${selectedKey.port || 22}` : '默认 22。'}>
                      <Input
                        id="project-ssh-port"
                        name="ssh_port"
                        type="number"
                        min="1"
                        max="65535"
                        value={form.ssh_port}
                        onChange={(event) => updateField('ssh_port', event.target.value)}
                        placeholder="22"
                        disabled={Boolean(form.ssh_key_ref)}
                      />
                    </Field>
                    <Field id="project-ssh-key" label="SSH 私钥路径" className="sm:col-span-2" hint={selectedKey ? `由密钥库提供：${selectedKey.path}` : '留空使用 SSH 默认身份（agent 或 ~/.ssh/id_*）。'}>
                      <div className="relative">
                        <KeyRound className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
                        <Input
                          id="project-ssh-key"
                          name="ssh_key"
                          value={form.ssh_key}
                          onChange={(event) => updateField('ssh_key', event.target.value)}
                          placeholder="~/.ssh/deploy_key"
                          disabled={Boolean(form.ssh_key_ref)}
                          autoCapitalize="none"
                          autoCorrect="off"
                          spellCheck={false}
                          className="pl-9 font-mono"
                        />
                      </div>
                    </Field>
                  </div>
                </FormSection>
              </div>
            </TabsContent>

            <TabsContent value="advanced" className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6 sm:py-6">
              <div className="space-y-6">
                <FormSection title="启动与构建覆盖" description="这些选项只在该项目有特殊需求时填写。">
                  <div className="grid gap-4 sm:grid-cols-2">
                    <Field
                      id="project-exec-start"
                      label="启动命令"
                      className="sm:col-span-2"
                      hint={isTomcat
                        ? 'Tomcat 模式由面板自动管理重启，无需填写启动命令。'
                        : form.service_script.trim()
                          ? '已填写启动脚本，本项会被忽略。'
                          : '在部署目录中执行；未填写启动脚本时使用。'}
                    >
                      <Input
                        id="project-exec-start"
                        name="exec_start"
                        value={form.exec_start}
                        onChange={(event) => updateField('exec_start', event.target.value)}
                        placeholder={isTomcat ? '由面板自动管理 Tomcat 重启' : form.service_script.trim() ? '已使用启动脚本，本项忽略' : 'start.sh start'}
                        disabled={isTomcat}
                        autoCapitalize="none"
                        autoCorrect="off"
                        spellCheck={false}
                        className="font-mono"
                      />
                    </Field>
                    <Field id="project-java-home" label="JDK 目录" hint="留空继承面板全局设置。">
                      <Input
                        id="project-java-home"
                        name="java_home"
                        value={form.java_home}
                        onChange={(event) => updateField('java_home', event.target.value)}
                        placeholder="留空 = 使用全局 JDK"
                        autoCapitalize="none"
                        autoCorrect="off"
                        spellCheck={false}
                        className="font-mono"
                      />
                    </Field>
                    <Field id="project-maven-home" label="Maven 目录" hint="留空继承面板全局设置。">
                      <Input
                        id="project-maven-home"
                        name="maven_home"
                        value={form.maven_home}
                        onChange={(event) => updateField('maven_home', event.target.value)}
                        placeholder="留空 = 使用全局 Maven"
                        autoCapitalize="none"
                        autoCorrect="off"
                        spellCheck={false}
                        className="font-mono"
                      />
                    </Field>
                  </div>
                </FormSection>

                {isTomcat ? (
                  <FormSection title="Tomcat 高级选项" description="一般无需填写，仅在共用 Tomcat 或包内有多个 WAR 时使用。">
                    <div className="grid gap-4 sm:grid-cols-2">
                      <Field id="project-context-path" label="上下文路径" hint="多应用共用 Tomcat、非 ROOT 部署时填写。">
                        <Input
                          id="project-context-path"
                          name="context_path"
                          value={form.context_path}
                          onChange={(event) => updateField('context_path', event.target.value)}
                          placeholder="留空 = 根路径"
                          autoCapitalize="none"
                          autoCorrect="off"
                          spellCheck={false}
                        />
                      </Field>
                      <Field id="project-war-name" label="WAR 文件名" hint="包内有多个 WAR 且需要指定其中一个时填写。">
                        <Input
                          id="project-war-name"
                          name="war_name"
                          value={form.war_name}
                          onChange={(event) => updateField('war_name', event.target.value)}
                          placeholder="留空自动识别包内 .war"
                          autoCapitalize="none"
                          autoCorrect="off"
                          spellCheck={false}
                          className="font-mono"
                        />
                      </Field>
                    </div>
                  </FormSection>
                ) : null}
              </div>
            </TabsContent>

            <TabsContent value="logs" className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6 sm:py-6">
              <div className="space-y-6">
                <FormSection
                  title="实时日志"
                  description="每个服务的日志文件名不同：填当前日志文件、历史目录和历史文件通配。不配置时按项目 ID 自动推导 info/error 两行。"
                >
                  <LogSourcesEditor
                    value={form.log_sources}
                    projectId={form.id}
                    onChange={(next) => {
                      setLogSourcesTouched(true);
                      updateField('log_sources', next);
                    }}
                  />
                </FormSection>
              </div>
            </TabsContent>
          </Tabs>

          {error ? (
            <div role="alert" className="mx-4 mb-3 flex shrink-0 items-start gap-2 rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive sm:mx-6">
              <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              <span className="break-words">{error}</span>
            </div>
          ) : null}

          <DialogFooter className="shrink-0 border-t border-border bg-muted/20 px-4 py-3 sm:justify-between sm:px-6">
            <div>
              {isEditing ? (
                <Button type="button" variant="destructive" onClick={() => void handleDelete()} disabled={busy}>
                  {deleting ? <Spinner size="sm" label="正在删除" /> : <Trash2 aria-hidden="true" />}
                  {deleting ? '删除中…' : '删除项目'}
                </Button>
              ) : null}
            </div>
            <div className="flex flex-col-reverse gap-2 sm:flex-row sm:items-center">
              <Button type="button" variant="ghost" onClick={() => onOpenChange(false)} disabled={busy}>取消</Button>
              <Button type="submit" disabled={busy} aria-busy={saving}>
                {saving ? <Spinner size="sm" label="正在保存" /> : <Save aria-hidden="true" />}
                {saving ? '保存中…' : '保存'}
              </Button>
            </div>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
