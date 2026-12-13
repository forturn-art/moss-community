# FDE 及运维平台：任务操作约定

## 首次接入

用已开通的独立账号登录，在左侧「平台接入」为本人设备和实际工具生成一次性邀请。平台接入接口为 `/api/v1/platform-access/guide`，其 `origin` 为正式服务地址。邀请绑定签发它的独立账号，十分钟内用一次；没有第二人审批。旧平台账号、网页登录令牌、客户端或对话凭据均不能迁入。

遇到 HTTP 401，先用 `client.py --check-connection` 从当前设备核原入口。401 表示中央收到了请求、当前凭据不被接受。若独立客户端仍有效，只在原对话重新登记；客户端也失效则由本人在「平台接入」签发新邀请，接入本机后回原对话登记。使用任务对应的独立账号，不复用旧凭据或改任务归属。

工具先生成 40–100 字符随机客户端凭据，保存在本人本机的 0600 文件。向 `/api/v1/client-access/begin` 提交 `plugin=fde-platform`、`kind=client`、实际 `client` 和 `tool`、本人说明 `developer`、`invitation` 和 `secret`。已有同版任务 CLI 可照常发送其旧插件标识；服务端只将此标识解析为本平台新授权，不接受旧凭据。网络中断先使用同一凭据查询 `/api/v1/client-access/poll`，不更换凭据盲重试。

随后用客户端凭据调用 `/api/v1/client-access/register`，提交 `plugin=fde-platform`、实际 `conversation`、`client` 和独立生成的对话 `secret`。对话凭据另存 0600 文件；不要打印、转发、手填其他人的身份或写入任务。已接入设备后续只登记当前真实对话。对话和客户端状态从平台接入读回；撤销客户端会撤销其全部对话，撤销一条对话不会撤销同设备其他对话。

## 读取、领取与回写

调用 `POST /api/v1/hosted-plugins/fde-task-management/invoke`，用对话凭据作为 Bearer，JSON 使用 `action`；服务器注入真实 `client`。注册和登记不等于领取。

- 先读 `contract` 和 `rules_current`。用 `list` 按 `page/page_size/search/state/category_id/mine` 分页，日常列表指定 `rules_view=reference`。已完成任务需显式过滤；按编号查 `get(view=current)`。需要历史时用 `get(view=full)` 或按 `task_section` 读取对应历史、轮次、里程碑与交付分区。
- 领取用 `claim`，提交 `id/expected_revision/scope/rules_revision/request_id`，成功后用 `get` 核对当前对话为负责人。冻结、已由他人领取、被替代或不在本人范围的任务不得执行。交回或交接用任务公开动作并读回；失联回收仍受当前任务管理权限约束。
- 写入同时提交最新 `rules_revision` 和本次 `request_id`，已有记录变更加 `expected_revision`。未知结果重试用原 ID 及相同内容；修订冲突先读回核对，不能覆盖新写入。业务拒绝不是断线成功。
- `progress` 提交 `milestone_kind` 和 `progress.done/gap/next`。类型为 `scope_confirmed/implementation_ready/loaded/verification/blocked/delivery_ready`。可附本轮变化的 `checks`：`id/result/evidence/version`；旧证据仍适用才复用。条目值为 `passed/failed/unverified/not_applicable`。
- `round_sync` 提交真实宿主 `round_id`、带时区 `occurred_at`、`stage` 和进展；附验收项时使用任务返回的 `acceptance_scope_hash` 作为 `scope_hash`。同轮同内容幂等。用 `round_get` 对照回执和当前修订；本地排队不等于中央已收到，不能借新对话伪造原轮或重领。
- 父子任务用 `split/task_children`，实跑用 `run_record`。原任务附件、导入导出、分类、统计、管理约定及提交动作保持各自的公开权限与校验。涉及文件范围时，使用 `contract.write_scope_contract` 指出的本平台在线核验；不可用即停止受限写入，不回退旧服务或本机白名单。

## 正式交付

当前领取者先执行 `validate_submission`，格式通过后才提交。交付包含 `scope_complete=true`、`implementation`、`changes`、`remaining`、`stage`、`docs_updated`、`artifacts` 与 `checks`。材料至少有一项已更新的文档，每项写 `kind/name/location/purpose/completed_at`；没有实际时间填 null。所有必需验收项须有真实版本、操作和读回证据，不用未检查或不适用冒充通过。

已有 CLI 的可靠收尾使用 `--finalize --round-id <真实宿主轮次>`、本对话 0600 凭据和实际交付请求文件。正式提交后 `get(view=current)` 核对最终状态、修订与验收；只发过请求、只完成构建或只提交回执都不是任务完成。
