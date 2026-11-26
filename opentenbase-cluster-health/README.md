# OpenTenBase 集群巡检 Skill

运维人员连接 OpenTenBase 的 CN 后，可以查看 `pgxc_node` 并检验 CN 能否把 SQL 发到目录中的 D 类节点。这个技能把两步检查封装为只读 CLI，供值班人员和 Agent 使用。

## 安装与运行

需要 Python 3.7+、`psql` 和可访问的 OpenTenBase 分布式集群 CN。将整个 `opentenbase-cluster-health` 目录复制到 Agent 客户端的技能目录，入口为 [SKILL.md](SKILL.md)。也可以在本目录直接运行。

配置受信任的 CN 连接。例如以下配置使用名为 `otb-lab` 的 libpq 服务，Shell 中假设已配置对应的 `pg_service.conf` 和密码文件。

```bash
PGSERVICE=otb-lab python3 scripts/inspect_cluster.py
PGSERVICE=otb-lab python3 scripts/inspect_cluster.py --inventory-only
```

也可以设置 `PGHOST`、`PGPORT`、`PGUSER`、`PGDATABASE`。需要口令时使用 libpq 密码文件（`PGPASSFILE`）。每次探测都会新建会话，因此请指定一个固定的 CN 入口。选择目录模式和探测模式时沿用目标集群的账号授权。在 Windows PowerShell 中设置 `$env:PGSERVICE = 'otb-lab'`，再运行 `python scripts/inspect_cluster.py`。

`--psql` 可指定可信客户端的完整路径。`--timeout` 默认 5 秒，作用于单次 `psql` 调用。脚本在客户端和会话中设置超时，按目录查询一次、每个可唯一定位的 D 类节点查询一次的顺序执行。

## 检查过程与输出

1. 在只读会话查询服务端版本、当前节点名和 `pg_catalog.pgxc_node`，核对当前节点在目录中属于 C 类。
2. 对每个 D 类节点从同一 CN 入口执行固定的 `EXECUTE DIRECT` 查询，比较目标节点返回的 `pgxc_node_name` 与目录中的节点名。拓扑查询保留目录中的主机和端口，路由由 CN 完成。
3. stdout 输出一份 JSON。顶层 `nodes` 是目录条目，`dn_probes` 是实际探测证据。探测需要目标账号拥有 `EXECUTE DIRECT` 权限。需要核对其他 CN、GTM 或备机进程时，使用集群管理工具分别取证。

| 退出码 | `status` | 含义 |
| --- | --- | --- |
| 0 | `ok` | CN 目录查询成功，所有 D 类节点返回预期节点名 |
| 0 | `inventory_only` | 成功读取 CN 目录，应按目录结果解读 |
| 1 | `degraded` | 至少一个 DN 探测失败，同一响应中保留其余 DN 的结果 |
| 2 | `error` | CLI 无法完成前置检查，查看顶层 `error.reason` |

常见错误包括 `connection_failed`（检查 CN 地址、端口、认证）、`psql_not_found`（检查客户端路径）、`timeout`（检查连接或查询时延）、`coordinator_required`（检查连接入口）、`no_data_nodes`（检查目录中的 D 类条目）。`permission_denied` 对应 SQLSTATE `42501`，可改用目录模式查看拓扑。其余 SQL 错误归入 `psql_failed`，输出可提取的 SQLSTATE。`node_name_mismatch` 和 `ambiguous_node_name` 标出路由返回标识不一致或目录节点名重复的情况。命令行语法错误由 `argparse`报告。

## 测试与演示

```bash
python3 -B -m unittest discover -s tests -v
```

[测试代码](tests/test_inspect_cluster.py)覆盖成功、目录模式、DN 探测失败后继续、节点名不符、连接失败、超时及异常输出。[演示记录](demo/README.md)包含真实 OpenTenBase 集群的命令和输出。

## 资料

- [OpenTenBase 部署与使用](https://github.com/OpenTenBase/OpenTenBase/blob/master/README_ZH.md)
- [Agent Skills 格式规范](https://agentskills.io/specification)
