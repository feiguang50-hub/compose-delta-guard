# ComposeDeltaGuard

把相册服务从 `archive` 目录搬到 `archive-next`，启动后照片全没了。两份配置明明都写着 `catalog:/var/lib/library`，为什么？

下面是[示例配置](examples/)里 Docker Compose 实际解析出的卷名。

```diff
  mount.replaced
    at "/var/lib/library"
-   volume [1]  "archive_catalog"
+   volume [2]  "archive-next_catalog"
    Direct mounts of the old source after this change: 0
```

容器里的路径没变，挂进去的卷换了。先核对项目名和备份，原始数据可能还在旧卷里。

[English](README.md) · [查看隐藏路径后的报告](examples/report.md)

## 自己试一次

使用 Python 3.10 或更高版本和 pipx。演示直接读取安装包里的两份配置，无需安装 Docker。

```sh
pipx install https://github.com/feiguang50-hub/compose-delta-guard/releases/download/v0.2.1/compose_delta_guard-0.2.1-py3-none-any.whl
compose-delta-guard --demo --show-storage
```

再看一眼 8090 端口。旧配置只允许本机访问，新配置改成了通配地址。外部能否连入还取决于主机和网络设置。

## 升级自己的服务

先在旧项目目录执行第一条命令。把 `/private` 换成仓库外的私有目录，**渲染结果可能包含密码和令牌**。

```sh
docker compose config --format json --output /private/before.json
```

切到新项目目录，把新配置直接传给对比工具，省去第二个临时文件。

```sh
docker compose config --format json | compose-delta-guard /private/before.json - --show-storage
```

两次渲染都要带上实际部署时使用的 `-f`、`-p`、`--profile` 和 `--env-file` 参数。如果目录变化会影响项目名，就保留这项差异。也可以直接传两个文件名，或把其中一个替换为代表标准输入的 `-`。

## 检查范围

- **存储**按服务和容器内路径匹配，挂载换序无需告警。优先使用显式卷名，外部卷沿用原名，默认卷结合项目名解析。检查绑定路径、只读选项、驱动配置等，同时统计新配置中其他挂载是否还引用旧来源。
- **端口**比较主机 IP、发布端口、容器端口、协议和发布选项。地址只显示回环、通配或指定 IP 等类别。
- **服务配置**提示镜像引用变化，统计环境变量增删改的数量，并提示服务设置和顶层定义变化。未识别的字段以 `other` 表示。

出现 `Mount access: read-only -> read-write`，表示挂载配置放开了只读限制。即使同时更换了卷，也会保留这条提示。实际能否写入还要看主机权限。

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
