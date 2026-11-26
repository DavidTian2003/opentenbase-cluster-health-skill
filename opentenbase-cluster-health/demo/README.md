# OpenTenBase 巡检演示记录

2026 年 11 月 21 日在 Docker 课程集群完成演示。管理端为 OpenTenBase v5.21.8，数据库客户端在 Linux 容器内使用 Python 3.7.3 与 OpenTenBase 自带的 `psql`。同一组单元测试也在 Windows Python 3.12 上运行。公开记录保留了实测结果。运行明细和原生 `psql` 查询日志见 [runs.json](runs.json)。

## 演示步骤

在技能目录按实际集群填写连接参数。示例使用 RFC 5737 文档地址和账号别名。请替换为你获准访问的测试集群的地址、端口和账号。

```bash
export PGHOST=192.0.2.10 PGPORT=11003 PGUSER=demo_admin PGDATABASE=postgres
python3 scripts/inspect_cluster.py
python3 scripts/inspect_cluster.py --inventory-only

PGPORT=11000 python3 scripts/inspect_cluster.py
PGPORT=11006 python3 scripts/inspect_cluster.py

PGUSER=demo_reader python3 scripts/inspect_cluster.py
PGUSER=demo_reader python3 scripts/inspect_cluster.py --inventory-only
```

命令应在已配置 `psql` 的终端执行。日志里的 `--psql /path/to/psql` 是路径占位值。换用自己的测试环境时，使用负责该集群的 CN、GTM 和 DN 地址，权限场景使用可登录并读取目录的受限账号。

## 观测结果

| 场景 | 退出码 | 结果 |
| --- | ---: | --- |
| 主 CN `11003`，全量巡检 | 0 | `ok`，4 条目录记录，`dn0001` 和 `dn0002` 分别返回正确标识 |
| 主 CN `11003`，仅目录 | 0 | `inventory_only`，4 条记录，探测数组为空 |
| 连接到 GTM `11000` | 2 | `error`，`error.reason=connection_failed` |
| 直接连接 DN `11006` | 2 | `error`，`error.reason=coordinator_required` |
| 受限账号，全量巡检 | 1 | `degraded`，保留 4 条目录记录，两个探测均为 `permission_denied`，SQLSTATE 为 `42501` |
| 受限账号，仅目录 | 0 | `inventory_only`，4 条记录，探测数组为空 |

`opentenbase_ctl status` 显示 8 个配置实例运行。CN 目录包含 1 条 C、2 条 D 和 1 条 G 记录。Agent 可引用两条通过的 D 类路由证据，其他进程的状态来自管理工具。受限账号的失败原因通过原生 `EXECUTE DIRECT` 核对，实验版本要求超级用户权限。目录模式保留原账号权限。

原生 `psql` 向 CN 端口执行 `SELECT 1` 返回 `1`、退出 0。换用同一地址的 GTM 端口，客户端显示连接被关闭并退出 2。这组对照也用于验证英文 README 的端口修正。
