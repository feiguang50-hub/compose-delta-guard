# ComposeDeltaGuard

[English](README.md) · [示例报告](examples/report.md) · [MIT 许可证](LICENSE)

**升级后，容器读到的还是原来的数据吗？** 在 NAS 或家庭服务器上部署前，先比较两份 Docker Compose 渲染结果。工具离线运行，无需连接 Docker。

例如，你把项目目录从 `archive` 改成 `archive-next`，容器仍然把 `catalog` 挂在 `/var/lib/library`。默认卷名却可能从 `archive_catalog` 变成 `archive-next_catalog`。打开新版相册时一片空白，旧数据可能还留在原来的卷里。

## 用示例试一次

使用 Python 3.10 或更新版本和 pipx，在任意目录执行下面两条命令即可运行内置示例，无需下载源码或安装 Docker。

```sh
pipx install https://github.com/feiguang50-hub/compose-delta-guard/releases/download/v0.1.1/compose_delta_guard-0.1.1-py3-none-any.whl
compose-delta-guard --demo
```

如果已下载源码，也可以在仓库根目录执行 `pipx install .`。没有 pipx 时，可在虚拟环境里把 `pipx install` 换成 `python -m pip install`。

[旧配置](examples/before.yaml)和[新配置](examples/after.json)使用模拟数据。工具报告 7 处变化，建议优先看 3 项。

| 报告中的标记 | 应该检查什么 |
| --- | --- |
| `project.name` | 项目名变了，检查是否因移动目录而意外更名。 |
| `mount.replaced` | 相同容器路径换了卷。新版所有服务都没有再引用原来的卷，请核对数据位置和备份。 |
| `port.added` | 8090 端口新增通配监听。结合 `port.removed` 可看到旧版只监听本机。实际能否从外部访问还取决于主机和网络。 |

使用 `--show-storage` 可在本机查看具体存储名称和路径。报告中的 `[1]`、`[2]` 是该服务在旧版或新版挂载列表中的序号，从 1 开始。

## 检查自己的服务

1. 在仓库外准备一个仅自己可读的目录，替换命令中的 `/private`。**快照可能含密码、令牌和私人路径。** 请勿提交、公开或作为 CI 附件上传。仅渲染可信的 Compose 文件。
2. 改配置之前，在旧项目目录执行第一行。准备好新版配置后，在实际计划部署的目录执行第二行。两次都按对应部署方式使用 `-f`、`-p`、`--profile`、`--env-file` 等参数。若移动目录会改变项目名，请保留这一差异。
3. 用第三行做本机对比。若发现挂载来源意外变化，先核对项目名、路径和备份，再决定是否升级。

```sh
docker compose config --format json --output /private/before.json
docker compose config --format json --output /private/after.json
compose-delta-guard /private/before.json /private/after.json --show-storage
```

Docker 官方文档介绍了[配置渲染](https://docs.docker.com/reference/cli/docker/compose/config/)、[项目命名](https://docs.docker.com/compose/how-tos/project-name/)和[卷名规则](https://docs.docker.com/reference/compose-file/volumes/)。

## 检查范围

- **存储**按服务和容器内路径匹配，挂载换序无需告警。优先使用显式卷名，外部卷沿用原名，默认卷结合项目名解析。检查绑定路径、只读选项、驱动配置等，同时统计新配置中其他挂载是否还引用旧来源。
- **端口**比较主机 IP、发布端口、容器端口、协议和发布选项。地址只显示回环、通配或指定 IP 等类别。
- **服务配置**提示镜像引用变化，统计环境变量增删改的数量，并提示服务设置和顶层定义变化。未识别的字段以 `other` 表示。

`CHECK` 表示建议优先核对，包括项目改名、移除服务、替换或移除卷与绑定挂载、挂载选项变化、新增非回环监听、端口设置变化以及权限变更。**新增服务也会检查**端口和 `privileged`、`user`、`network_mode`、`cap_add` 等设置。其他差异显示为 `INFO`。

两类容易忽略的存储变化也会提示核对。

- `mount.shadowed` 表示新挂载可能遮住旧卷或绑定目录里的文件。例如，在原有 `/files` 下新增一个 `/files/album` 临时盘后，原有照片可能不可见。可以在本机用 `--show-storage` 查看两处路径。
- `service.volumes_from` 表示[继承挂载](https://docs.docker.com/reference/compose-file/container-spec/#volumes_from)有变化，请检查来源服务或容器以及读写权限。工具不会展开继承挂载，统计来源引用次数时只计算直接挂载。

## 分享报告与接入 CI

```sh
compose-delta-guard --demo -f markdown > report.md
compose-delta-guard --demo -f json --fail-on attention
```

第二个示例按预期返回 **1**。JSON 包含 `status`（`unchanged`、`changed` 或 `attention`）、`attention` 数量、`storage_details` 和 `findings`。每条记录含 `service`（项目级变动为 null）、`code`、`level`、`message`。

| 退出码 | 含义 |
| --- | --- |
| 0 | 比较成功且未触发拦截条件。默认 `--fail-on never` 下，有差异也返回 0。 |
| 1 | 使用 `--fail-on attention` 时出现 CHECK，或使用 `--fail-on change` 时出现任意变化。 |
| 2 | 参数错误、文件无法读取或快照格式不支持。 |

报告保留服务名、端口号、协议、绑定范围和挂载序号，分享前请确认这些信息可以公开。默认隐藏具体 IP、项目名、存储路径、卷名、镜像引用、环境变量名与值、命令和标签内容。只有终端文本和 JSON 允许用 `--show-storage` 显示挂载来源与目标。

## 使用边界与开发

每个文件须为一份已渲染的 UTF-8 YAML 或 JSON 文档，大小不超过 8 MiB。`.json` 文件按严格 JSON 格式读取。端口和挂载需采用展开格式，环境变量需采用映射形式。不支持重复键或 YAML 别名。请先用 Compose 验证配置。

缺少引用不能证明数据已删除。工具按字面路径比较绑定挂载，无法追踪匿名卷的真实身份。Compose 版本、默认值和启用的配置组都可能影响结果。工具不会检查运行中的容器、文件内容、符号链接、同名镜像标签背后的更新或备份，也不会部署、迁移或改动服务。

在虚拟环境中运行测试和构建安装包。

```sh
python -m pip install -e . build
python -m unittest discover -s tests -v
python -m build
```

遇到误报或漏报，欢迎用两份最小化的**模拟快照**和预期结果[提交问题](https://github.com/feiguang50-hub/compose-delta-guard/issues)。请勿上传实际使用的配置。
