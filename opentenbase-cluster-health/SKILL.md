---
name: opentenbase-cluster-health
description: Inspect an OpenTenBase distributed cluster by listing the connected coordinator's pgxc_node catalog and checking SQL routing to data nodes. Use for OpenTenBase 节点清单、集群巡检 and CN to DN connectivity triage.
license: BSD-3-Clause
---

# OpenTenBase 集群巡检

1. 使用用户指定的固定 CN 入口。复用 `PGSERVICE` 或已有的 `PGHOST`、`PGPORT`、`PGUSER`、`PGDATABASE` 和密码文件。Python 3.7+ 与 `psql` 的配置示例见 [README.md](README.md)。
2. 在技能目录运行 `python3 scripts/inspect_cluster.py`，读取退出码和 stdout 中的 JSON。用户指定查看拓扑，或连接账号只获准查目录时，使用 `--inventory-only`。探测 SQL 使用 `EXECUTE DIRECT`，需要当前账号在目标版本有对应权限。
3. 汇报 `coordinator`、目录条目数和 `dn_probes` 中每个 DN 的结果。若返回 `degraded`，按 `reason` 保留已通过的证据和失败原因。`permission_denied` 表示当前账号缺少执行权限，可用 `--inventory-only` 获取目录。若返回 `error`，先看顶层 `error.reason`，再核对客户端、CN 入口或目录权限。

`ok` 表示这次连接的 CN 已完成目录查询，且目录中的 D 类节点都返回了预期节点名。进程、GTM、备机和复制状态需要另外从集群管理工具取证。脚本只执行内置查询。
