# 部署 war 包（面板 Tomcat 模式）

**结论：面板支持外部 Tomcat，只要把 `deploy_mode` 设成 `tomcat`，并填一个 Tomcat 目录。**
war 和 jar 的区别不在打包，而在「谁来托管、怎么替换、怎么重启」。

---

## 一、先搞清楚：war 和 jar 的差别

jar 包通常是**可执行**的（内嵌 Tomcat）：

```bash
java -jar app.jar
```

war 包是**交给容器**的，启动方式取决于你用哪种容器：

| 方式 | 启动 | 面板怎么接 |
|---|---|---|
| **A. 外部 Tomcat** | 把 war 放进 `webapps/` | `deploy_mode: tomcat`（本文重点） |
| **B. 内嵌 Tomcat**（Spring Boot war） | `java -jar app.war` | 和普通 service 模式一样，只是 `artifact` 改成 `.war` |
| **C. 独立容器进程** | Docker / Jetty runner | 面板不直接管 Docker，需自定义启动脚本 |

---

## 二、方式 B：Spring Boot war 当 jar 跑（最简单）

如果项目是 Spring Boot、`pom.xml` 里是 `<packaging>war</packaging>`，并且主类继承了
`SpringBootServletInitializer`，war 可以直接 `java -jar` 运行（`spring-boot-starter-tomcat` 不能是 `provided`）。

### 面板配置

```json
{
  "id": "order-service",
  "name": "订单服务",
  "transport": "ssh",
  "deploy_mode": "service",
  "workdir": "D:/work/order-service",
  "build_cmd": "mvn -B -DskipTests package",
  "artifact": "target/order-service-2.1.0.war",
  "exec_start": "java -Xms512m -Xmx1g -jar {root}/app/order-service-2.1.0.war",
  "remote_root": "/opt/apps/order-service",
  "hosts": ["10.0.2.11"],
  "ssh_key_ref": "prod-key"
}
```

这种方式下 war 和 jar 的**唯一区别**是产物后缀；部署流程、备份、回滚完全一样。

---

## 三、方式 A：外部 Tomcat（重点）

### 3.1 关键问题：Tomcat 不跟随软链

Tomcat 启动时会把 `webapps/<应用>.war` 解包到 `webapps/<应用>/`，并缓存类加载器。
**它不会跟随 `current` 软链重新解包**。所以外部 Tomcat 的「切换版本」= 替换 `webapps/` 里的 war 文件 + 重启 Tomcat。

面板的 Tomcat 模式就是按这个思路做的：不搞软链，直接把 war 放进 `webapps/`。

### 3.2 最简配置（4 项）

```json
{
  "id": "video3g",
  "name": "视控WEB",
  "transport": "ssh",
  "deploy_mode": "tomcat",
  "workdir": "D:/work/video3g",
  "build_cmd": "mvn -B -DskipTests package",
  "artifact": "target",
  "tomcat_home": "/root/soft/apache-tomcat-9.0.86-end",
  "deploy_as": "ROOT.war",
  "hosts": ["10.0.2.12"],
  "ssh_key_ref": "repo-deploy",
  "keep_releases": 3
}
```

| 你填的字段 | 面板自动得出 |
|---|---|
| `tomcat_home` | `tomcat_webapps = <home>/webapps`；`remote_root = <home>`（**就是 Tomcat 根目录本身，不再套一层 `deploy/`**）；启动命令固定为 `sh {root}/bin/tc-restart.sh`；工作目录 = `<home>` |
| `artifact: target` | 自动挑 `target/` 里**最新的 .war**（忽略 `-sources` / `-javadoc`） |
| `deploy_as` 留空 | 默认 `ROOT.war`（Tomcat 独占时走根路径） |

部署后 Tomcat 根目录长这样：`<home>/app/`（当前产物）、`<home>/bak/app|war/`（备份）、
`<home>/bin/tc-restart.sh`（重启脚本）、`<home>/temp/`（上传包与重启用临时文件），
和 Tomcat 自己的 `conf/ logs/ webapps/ work/` 并列。

> 老版本面板把部署目录默认成 `<home>/deploy`。现在这个默认值已经去掉；老项目在面板里
> 打开保存一次就会变回 `<home>`。服务器上旧的 `<home>/deploy/{app,bak,bin}` 需要手工搬到
> `<home>/` 下（建议先备份），否则上一次的 `bak/` 备份不会出现在新的部署目录里。

> 也可以不填 `tomcat_home`，直接填 `tomcat_webapps`（如 `/opt/tomcat/webapps`）；
> 面板会从 `webapps` 的上一级反推 `tomcat_home`，部署目录同样是反推出来的 Tomcat 根目录。

### 3.3 产物路径三种写法

```jsonc
"artifact": "target"          // 目录：自动挑最新 .war   ← 推荐，升级版本不用改
"artifact": "target/*.war"    // glob：自动挑最新匹配项
"artifact": "target/app.war"  // 具体文件：原样使用
```

以后 war 从 `0.15.2` 升到 `0.15.3`，**面板配置一个字都不用改**。

### 3.4 一次发布在服务器上发生什么

```
1. 上传包到 <remote_root>/temp/
2. 校验 sha256
3. <remote_root>/app → <remote_root>/bak/app/<时间戳>/     # 备份上一版产物（内含 war）
4. 解压新包到 <remote_root>/temp/unpack.* → <remote_root>/app/
5. Tomcat 钩子：
   - webapps 里现有的 DEPLOY_AS（默认 ROOT.war）备份到 <remote_root>/bak/war/<时间戳>/
   - 删除 webapps 里的同名解包目录（否则 Tomcat 继续跑旧代码）
   - 把 <remote_root>/app/<war> 原子替换到 webapps/<DEPLOY_AS>
6. 执行 sh <remote_root>/bin/tc-restart.sh
   - 按 catalina.base=<tomcat_home> 精确匹配 PID
   - SIGTERM 优雅关闭，默认等 20 秒，超时才 kill -9
   - 清理残留 catalina.pid，执行 bin/startup.sh
7. 清理旧备份（保留 keep_releases 个）
```

`tc-restart.sh` 每次部署都会重新安装，内容固定：

| 命令 | 行为 |
|---|---|
| `sh tc-restart.sh` | 重启（默认） |
| `sh tc-restart.sh status` | 查看状态，未运行返回非 0 |
| `sh tc-restart.sh stop` | 只停止 |
| `sh tc-restart.sh start` | 只启动 |

### 3.5 ROOT.war 还是应用名.war

| 场景 | `deploy_as` | 访问路径 |
|---|---|---|
| 这台 Tomcat 只跑你一个应用（推荐） | `ROOT.war` | `http://host:8080/` |
| 多应用共用 Tomcat | `order-service.war` | `http://host:8080/order-service/` |

> `deploy_as` 只填文件名，不能带路径。`context_path` 目前只是配置项，面板不会把它传给 Tomcat；
> 真正决定访问路径的是 `deploy_as` 的 war 文件名，或应用里的 `server.servlet.context-path`。

### 3.6 回滚

面板点 **回滚**：

1. 把当前 `app/` 另存到 `bak/app/<当前时间>/`
2. 把 `bak/app/<目标时间戳>/` 换回 `app/`
3. 把 `bak/war/<同一时间戳>/` 里的 war 换回 `webapps/`
4. 执行 `tc-restart.sh` 重启 Tomcat
5. 从 `app/.deploy-manifest.json` 读出实际恢复的版本号，写入历史

> **Tomcat 模式失败不会自动回滚**：如果 war 写入 webapps 或 Tomcat 重启失败，面板只会把任务标记失败；
> `bak/app/` 和 `bak/war/` 里仍有上一版，需要点「回滚」或重新发布。
> 这与 service 模式（启动脚本失败自动还原 `app/`）不同，务必注意。

### 3.7 健康检查

面板发布/重启后会按项目配置探一次健康（`health_method`）：

| 方式 | 对 Tomcat 场景的用法 |
| --- | --- |
| `http` | 填 `http://127.0.0.1:8080/` 或应用的 `actuator/health`；2xx/3xx 算健康 |
| `port` | 填 Tomcat 的 8080，端口能连上就算健康（最省事，但不保证应用已加载完） |
| `cmd` | 例如 `curl -fsS http://127.0.0.1:8080/actuator/health`，退出码 0 算健康 |

不通过 + `health_gate` 打开（默认）→ 自动回到 `bak/app/` + `bak/war/` 里的上一版并重启，本次发布算失败。
什么都没配 = 不检查，只看 `tc-restart.sh` 的退出码。

需要手工确认时：

```bash
sh /opt/apps/video3g/bin/tc-restart.sh status
tail -100 /root/soft/apache-tomcat-9.0.86-end/logs/catalina.out
curl -fsS http://127.0.0.1:8080/actuator/health
```

> 注意区分：**健康检查失败**会自动回滚（`bak/app` + `bak/war` 配对还原）；
> 而 war 写入 `webapps` 或 `tc-restart.sh` 自己失败时，面板只把任务标记失败、保留 `bak/`，
> 由你决定点「回滚」还是重发。

---

## 四、Spring Boot war 的 pom 配置

```xml
<packaging>war</packaging>

<!-- 交给外部 Tomcat 时，内嵌 Tomcat 必须是 provided -->
<dependency>
  <groupId>org.springframework.boot</groupId>
  <artifactId>spring-boot-starter-tomcat</artifactId>
  <scope>provided</scope>
</dependency>

<build>
  <finalName>order-service</finalName>   <!-- 可选：产物固定名字 -->
</build>
```

主类：

```java
public class Application extends SpringBootServletInitializer {
    @Override
    protected SpringApplicationBuilder configure(SpringApplicationBuilder builder) {
        return builder.sources(Application.class);
    }
}
```

---

## 五、Tomcat 部署的四个真实坑

### 坑 1：旧的解包目录还在，war 覆盖了但不生效

Tomcat 会把 `order-service.war` 解包成 `webapps/order-service/`。只替换 war、不删旧目录，Tomcat 可能仍跑旧目录。
面板的钩子会先 `rm -rf` 同名解包目录，再替换 war。

### 坑 2：热部署失败后，应用直接没了

Tomcat 的部署是「先卸载旧应用，再加载新应用」。如果新 war 有依赖缺失或 Spring 启动失败，
旧应用已经被卸载，新应用起不来 → 服务不可用。**这是外部 Tomcat 的固有风险**，面板的备份只能让你回滚，不能保证无缝。

**建议**：发布窗口选低峰；首次接入先在测试机验证 war 能正常启动。

### 坑 3：上下文路径和端口

Tomcat 默认 8080；war 叫 `order-service.war` 时访问路径是 `/order-service/`，叫 `ROOT.war` 才是 `/`。
如果路径不对，先确认 `deploy_as` 和 `server.servlet.context-path`。

### 坑 4：权限与进程归属

`tc-restart.sh` 以当前 SSH 用户执行 `bin/startup.sh`。如果 Tomcat 原本由 systemd 或其他用户启动，
面板启动的 Tomcat 可能和原来不是同一个实例。建议：
- 统一用同一个部署账号启动 Tomcat；
- 或把面板的 `tomcat_home` 指向该实例，并确认进程属主一致。

---

## 六、验证清单（war 专用）

```bash
ROOT=/opt/apps/video3g
TOMCAT=/root/soft/apache-tomcat-9.0.86-end

# 1) 当前产物
ls -la "$ROOT/app"
cat "$ROOT/app/.deploy-manifest.json"

# 2) webapps 里的 war 时间戳
ls -l --time-style=full-iso "$TOMCAT/webapps/ROOT.war"

# 3) 解包目录是否更新
ls -ld "$TOMCAT/webapps/ROOT"

# 4) Tomcat 进程
ps -ef | grep "[c]atalina.base=$TOMCAT"

# 5) 应用真的起来了
tail -100 "$TOMCAT/logs/catalina.out" | grep -E 'Deployment of|startup|SEVERE'
curl -fsS http://127.0.0.1:8080/actuator/health

# 6) 备份可回滚
ls -1dt "$ROOT"/bak/app/* | head
ls -1dt "$ROOT"/bak/war/* | head
```

---

## 七、一句话总结

| | jar | war（内嵌） | war（外部 Tomcat） |
|---|---|---|---|
| **打包** | 完全一样 | 完全一样 | 完全一样 |
| **面板模式** | `service` | `service` | `tomcat` |
| **启动** | `java -jar` | `java -jar` | `tc-restart.sh` |
| **版本切换** | 换 `app/` 目录 | 换 `app/` 目录 | 换 `webapps/*.war` + 重启 |
| **回滚** | 换回 `bak/app/<ts>` | 换回 `bak/app/<ts>` | 同时换回 `bak/app` 与 `bak/war` |
| **风险** | 低 | 低 | 热部署失败可能短暂不可用 |

**能选 jar 就选 jar**：面板路径最简单、回滚最直接。
**必须用外部 Tomcat**：用 `deploy_mode: tomcat`，接受「替换 war + 重启」的窗口，发布选低峰。
