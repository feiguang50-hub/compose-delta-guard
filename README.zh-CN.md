# ComposeDeltaGuard

比较两份 Docker Compose 配置，列出卷、挂载权限、端口和服务设置的变化。

[English](README.md) · [示例配置](examples/) · [Markdown 报告](examples/report.md)

```sh
compose-delta-guard before.json after.json --show-storage
```

```diff
  mount.replaced
    at "/var/lib/library"
-   volume [1]  "archive_catalog"
+   volume [2]  "archive-next_catalog"
    Remaining direct mounts of old source: 0
```

这个例子里，项目名从 `archive` 改成了 `archive-next`。容器路径仍是 `/var/lib/library`，对应的卷名变了。新配置里没有服务直接挂载旧卷。旧卷是否还在，需要到主机上确认。

## 安装

需要 Python 3.10 或更高版本和 pipx。`--demo` 读取内置示例，无需启动 Docker。

```sh
pipx install https://github.com/feiguang50-hub/compose-delta-guard/releases/download/v0.4.0/compose_delta_guard-0.4.0-py3-none-any.whl
compose-delta-guard --demo --show-storage
```

## 直接用 `--git` 或 `--render` 对比

如果本机装有 Docker Compose，可以直接对比，不必手动导出临时快照文件：

```sh
# 对比 Git 历史版本与当前工作区（保留默认项目名）
compose-delta-guard --git HEAD --show-storage

# 对比两个 Git 提交
compose-delta-guard --git HEAD~1..HEAD --fail-on attention

# 直接渲染并对比两份 Compose 文件或目录
compose-delta-guard --render old/compose.yaml new/compose.yaml --show-storage
```

可配合 `--compose-file`、`-p` / `--project-name`、`--profile` 和 `--env-file` 传入实际部署参数。`--env-file` 会按当前工作目录解析，以便未纳入 Git 的本地 `.env` 文件同样作用于历史版本。`--git` 在临时目录中保留仓库与子目录末级名称，避免省略 `name:` 时误报项目改名。

## 比较已渲染的快照（无需 Docker）

在旧项目目录里运行以下命令。把 `/private` 换成仓库外的私有目录，**渲染结果可能包含密码和令牌**。

```sh
docker compose config --format json --output /private/before.json
```

在新项目目录中，用管道传入新配置。

```sh
docker compose config --format json | compose-delta-guard /private/before.json - --show-storage
```

两次渲染都要带上实际部署时使用的 `-f`、`-p`、`--profile` 和 `--env-file` 参数。如果目录变化会影响项目名，就保留这项差异。也可以直接传两个文件名，或把其中一个替换为代表标准输入的 `-`。

## 检查范围

- **存储**按服务和容器内路径匹配，挂载换序无需告警。优先使用显式卷名，外部卷沿用原名，默认卷结合项目名解析。检查绑定路径、只读选项、驱动配置等，同时统计新配置中其他挂载是否还引用旧来源。
- **端口**比较主机 IP、发布端口、容器端口、协议和发布选项。地址只显示回环、通配或指定 IP 等类别。
- **服务配置**提示镜像引用变化，统计环境变量增删改的数量，并提示服务设置和顶层定义变化。未识别的字段以 `other` 表示。

出现 `Mount access: read-only -> read-write`，表示挂载配置放开了只读限制。即使同时更换了卷，也会保留这条提示。实际能否写入还要看主机权限。

`CHECK` 表示建议优先核对，包括项目改名、移除服务、替换或移除卷与绑定挂载、挂载选项变化、新增非回环监听、端口设置变化以及权限变更。对新增服务也检查端口和 `privileged`、`user`、`network_mode`、`cap_add` 等设置。其他差异显示为 `INFO`。

- `mount.moved` 表示同一服务把同一个具名卷或绑定目录挂到了新位置。如果从 `/data` 改到 `/data/archive` 的同时放开只读限制，两项变化会一起列出。只有来源在新旧两边都各出现一次才会配对。
- `port.binding` 表示主机绑定地址改变，服务、主机端口、容器端口和协议保持不变。只有一对地址能对应时才合并。即使两个地址都是回环地址，也会提示变更。同一服务有多条绑定时，`before #2` 表示旧配置渲染后 `ports` 列表中的第 2 项，`after #1` 表示新列表中的第 1 项。JSON 的 `port_positions` 也从 1 开始计数。
- `mount.shadowed` 表示新挂载可能遮住旧卷或绑定目录里的文件。例如，在原有 `/files` 下新增一个 `/files/album` 临时盘后，原有照片可能不可见。可以在本机用 `--show-storage` 查看两处路径。
- `service.volumes_from` 表示[继承挂载](https://docs.docker.com/reference/compose-file/container-spec/#volumes_from)有变化，请检查来源服务或容器以及读写权限。工具不会展开继承挂载，统计来源引用次数时只计算直接挂载。

## 分享报告与接入 CI

```sh
compose-delta-guard --demo -f markdown > report.md
compose-delta-guard --demo -f json --fail-on attention
```

第二条命令检测到 `CHECK` 项，退出码为 1。JSON 包含 `status`（`unchanged`、`changed` 或 `attention`）、`attention` 数量、`storage_details` 和 `findings`。每条记录含 `service`（项目级变动为 null）、`code`、`level`、`message`。

| 退出码 | 含义 |
| --- | --- |
| 0 | 比较成功且未触发拦截条件。默认 `--fail-on never` 下，有差异也返回 0。 |
| 1 | 使用 `--fail-on attention` 时出现 CHECK，或使用 `--fail-on change` 时出现任意变化。 |
| 2 | 参数错误、文件无法读取或快照格式不支持。 |

报告保留服务名、端口号、协议、绑定范围和挂载序号，分享前请确认这些信息可以公开。默认隐藏具体 IP、项目名、存储路径、卷名、镜像引用、环境变量名与值、命令和标签内容。只有终端文本和 JSON 允许用 `--show-storage` 显示挂载来源与目标。

## 限制与开发

每个文件须为一份已渲染的 UTF-8 YAML 或 JSON 文档，大小不超过 8 MiB。`.json` 文件按严格 JSON 格式读取。端口和挂载需采用展开格式，环境变量需采用映射形式。不支持重复键或 YAML 别名。请先用 Compose 验证配置。

缺少引用不能证明数据已删除。工具按字面路径比较绑定挂载，无法追踪匿名卷的真实身份。Compose 版本、默认值和启用的配置组都可能影响结果。工具不会检查运行中的容器、文件内容、符号链接、同名镜像标签背后的更新或备份，也不会部署、迁移或改动服务。

在虚拟环境中运行测试和构建安装包。

```sh
python -m pip install -e . build
python -m unittest discover -s tests -v
python -m build
```

遇到误报或漏报，欢迎用两份最小化的**模拟快照**和预期结果[提交问题](https://github.com/feiguang50-hub/compose-delta-guard/issues)。请勿上传实际使用的配置。
