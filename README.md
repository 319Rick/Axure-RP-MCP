# Axure RP MCP

让 AI 通过 MCP 读取桌面 Axure RP 工程，直接创建和编辑原生元件、表格、动态面板与交互。保存后，你可以在 Axure 里继续修改 `.rp` 文件，用 **F5** 验证操作结果。

**v1.0.0 · Windows 正式版**　[下载 Windows 包](https://github.com/319Rick/Axure-RP-MCP/releases/download/v1.0.0/Axure-RP-MCP_Windows_v1.0.zip) · [SHA-256 校验文件](https://github.com/319Rick/Axure-RP-MCP/releases/download/v1.0.0/SHA256SUMS.txt) · [发布说明](docs/RELEASE_v1.0.md)

[快速开始](#快速开始) · [第一次读写](#第一次读写) · [原生交互示例](#原生交互示例) · [工具清单](#工具清单) · [常见问题](#常见问题)

**从 v0.5 升级**　1.0 保留 49 个工具及原有变量格式，修复 Release 桥接查找和复制后重做层级错误，增强复杂分组校验及缩表失败时的数据恢复。已有配置可复用，升级后请更新脚本路径、重启客户端并复核工作副本。

## 安装前确认

| 需要准备 | v1.0 支持范围 |
| --- | --- |
| 设计工具 | Windows 上已安装并激活的 **Axure RP 11.0.0.4150**，内置 CLR **10.0.10** |
| Python | **3.10 及以上**，运行时只用标准库。v1.0 实测 Python 3.14 |
| AI 客户端 | 支持本地 **STDIO** 服务的 MCP 客户端。可使用 [Codex 的 TOML 示例](examples/codex-config.toml) 或[通用 JSON 示例](examples/mcp-config.json) |
| 测试工程 | 一个已保存、可写的 `.rp` 副本。请在副本里新建一张名称唯一的空白页并保存，命名为 `Demo` |

Windows 包内含本项目的桥接 DLL，无需编译。Axure 软件和授权需自行准备。其他编辑器构建及 macOS 不在本版正式支持范围内。未知构建会在访问文档模型前被拦截，可用 `axure_compatibility` 诊断。见[版本适配说明](docs/COMPATIBILITY.md)。

## 快速开始

### 1. 下载并校验

从 [v1.0.0 正式发布页](https://github.com/319Rick/Axure-RP-MCP/releases/tag/v1.0.0) 下载 Windows ZIP 和 `SHA256SUMS.txt`，在下载目录执行：

```powershell
Get-FileHash .\Axure-RP-MCP_Windows_v1.0.zip -Algorithm SHA256
```

将结果与校验文件中 **Windows 包**所在行的摘要比对，字母大小写不影响结果。匹配后解压到新目录。升级时保留旧目录，避免旧版脚本与新版 DLL 混用。

<details>
<summary>从源码构建，适合需要修改桥接的开发者</summary>

下载[源码包](https://github.com/319Rick/Axure-RP-MCP/releases/download/v1.0.0/Axure-RP-MCP_Source_v1.0.zip)，安装 .NET 10 SDK。在包含 `start_axure.py` 的目录执行：

```powershell
dotnet build bridge/AxureBridge.csproj -c Release -f net10.0 -p:TargetFrameworks=net10.0
```

便携包的 DLL 在 `bridge/dist/net10.0/`，源码编译结果通常在 `bridge/bin/Release/net10.0/`。启动器能识别 Debug 和 Release 目录。存在多个适用的文件时，选择修改时间最新的 DLL。需要固定版本时，启动前显式设置 `AXURE_BRIDGE_DLL`。

</details>

### 2. 用桥接启动工程副本

请将命令和配置中的尖括号占位符替换成实际绝对路径。启动命令、客户端配置和诊断命令中的 **工程路径与端口必须一致**。在包含 `start_axure.py` 和 `run_mcp.py` 的目录打开 PowerShell，执行：

```powershell
python start_axure.py --exe "<AXURE_EXECUTABLE>" --file "<ABSOLUTE_WORKING_COPY.rp>" --port 41999
```

等工程加载完成并处理恢复、许可等弹窗。下面的命令会读取版本和文档状态，适合在接入 AI 之前排查连接：

```powershell
python tools/doctor.py --port 41999 --file "<ABSOLUTE_WORKING_COPY.rp>"
```

确认 `documentAccessAllowed` 和 `expectedFileMatches` 都是 `true`，`blocking_dialogs` 为空。PowerShell 可用 `$LASTEXITCODE` 查看诊断结果，`0` 表示通过，`2` 表示需要处理。

### 3. 在客户端注册 MCP

以下为通用 JSON 配置。把服务条目合并到现有配置中。Windows 路径可使用正斜杠，保留带空格的路径为一个完整参数。

```json
{
  "mcpServers": {
    "axure-rp-mcp": {
      "command": "<PYTHON_EXECUTABLE>",
      "args": ["<PROJECT_DIRECTORY>/run_mcp.py"],
      "env": {
        "AXURE_AUTO_LAUNCH": "0",
        "AXURE_MCP_PORT": "41999",
        "AXURE_EXPECTED_FILE": "<ABSOLUTE_WORKING_COPY.rp>"
      }
    }
  }
}
```

- `command` 指向能运行上面命令的 Python 解释器，`args` 指向解压目录内的 `run_mcp.py`。
- `AXURE_AUTO_LAUNCH=0` 禁止客户端在断线时自动启动编辑器。显式指定 `AXURE_MCP_PORT` 可避免连上另一实例。
- `AXURE_EXPECTED_FILE` 把普通工具限定到工作副本。文件不匹配时会拒绝写入，`axure_open_file` 也不能切换到别的文件。需要换工程时，先更新目标路径，再重新连接。

保存配置并重启客户端或刷新工具列表。先发送下面这条只读指令：

> 依次调用 `axure_compatibility`、`axure_status` 和 `axure_list_pages`。确认版本受支持，目标文件已配置且匹配，没有阻塞对话框。列出页面名称和 ID，先不要修改工程。

核对 `document.file` 是工作副本，`target.configured` 与 `target.matches` 都是 `true`，且 `blocking_dialogs` 为空。检查发生在操作前，编辑期间请保持当前工程不变。

桥接只接收本机连接。模型能否接触到原型内容还取决于客户端的设置。先用匿名工程跑通示例，再决定可以接入哪些项目。

## 第一次读写

下面做一个开关。点击按钮时显示“通知已开启”，再次点击时收起提示。可以直接让 AI 按步骤执行，也可将 JSON 作为指定工具的参数。预检通过只表示可以继续，写入后还要检查实际保存结果。

### 第一步，在空白页预检两个元件

先从 `axure_list_pages` 确认 `Demo` 只对应一页，且没有同名元件。调用 `axure_batch_write`：

```json
{
  "page_name": "Demo",
  "dry_run": true,
  "widgets": [
    {
      "kind": "button", "name": "notifySwitch", "text": "切换通知",
      "x": 24, "y": 32, "width": 136, "height": 44
    },
    {
      "kind": "shape", "name": "notifyTip", "text": "通知已开启",
      "x": 180, "y": 32, "width": 124, "height": 44, "visible": false
    }
  ]
}
```

预检应返回 `ok: true`、`planned: 2` 和 `saved: false`。核对页面后，将同一请求的 `dry_run` 改成 `false`，提交一次。检查 `saved: true` 和 `created: 2`，记下返回的 `page_id`。如果页面有重名，用 `page_id` 替换请求里的 `page_name`，两者只传一个。

### 第二步，读回页面

用 `axure_verify_page` 核对以下属性。校验时去掉 `dry_run`，只列出需要核对的字段。

```json
{
  "page_name": "Demo",
  "widgets": [
    {"name": "notifySwitch", "text": "切换通知", "width": 136},
    {"name": "notifyTip", "text": "通知已开启", "visible": false}
  ]
}
```

预期 `ok: true`。失败时先看 `mismatches`。初始可见性以 `InitialVisible` 为准。若要顺便排查多出来的元件，可在专用空白测试页使用 `exact: true`。

## 原生交互示例

将下面的 `page_id` 换成上一步读到的值，调用 `axure_add_native_cases`。这里用一个独立的项目变量 `DemoNotify` 记录状态。请先确认这个名字没有被工程的其他流程使用。

```json
{
  "page_id": "11111111-1111-1111-1111-111111111111",
  "widget": "notifySwitch",
  "event": "OnClick",
  "variable": "DemoNotify",
  "create_if_missing": true,
  "dry_run": true,
  "cases": [
    {
      "when": {"equals": "1"},
      "actions": [
        {"action": "assign", "value": "0"},
        {"action": "hide", "target": "notifyTip"}
      ]
    },
    {
      "actions": [
        {"action": "assign", "value": "1"},
        {"action": "show", "target": "notifyTip"}
      ]
    }
  ]
}
```

预检通过后，将 `dry_run` 改为 `false` 执行一次。检查 `saved: true`，用 `axure_get_interactions` 查看按钮的两个分支。保存后重新打开工程，从 `Demo` 页按 **F5**：提示初始隐藏，第一次点击后可见，第二次点击后隐藏。再点两次，结果应相同。

**扩展到授权原型。** 每位成员使用独立变量。例如用 `"0"` 表示未授权、`"1"` 表示可办理、`"2"` 表示已撤权。权限页和提交页读取同一个成员变量，提交时再次判断权限。动态面板的左、右滑动可分别绑定关闭和开启动作。正式业务系统仍需在服务端核验权限。

- 支持 `OnLoad`、`OnClick`、`OnSwipeLeft`、`OnSwipeRight`。左右滑动要求动态面板。同一元件已有相同事件时会拒绝重复绑定。
- 每个事件比较一个项目变量，取值是字符串 `"0"`、`"1"`、`"2"`。最多四个有序分支，每个分支最多十二个动作。用 `equals` 或 `differs` 比较。无条件分支只能放在最后。
- `axure_batch_write` 每次向一页追加 1–60 个新元件，支持 `shape`、`button`、`textbox`、`textarea`。修改已有元件请用 `axure_update_widget` 或 `axure_style_widget`。批量写入和校验还支持四边内距、水平与垂直对齐、粗体。

## 工具清单

Windows 提供 **49 个工具**，其中 `axure_add_widget` 支持 17 类独立元件。要找工具时，可以按任务选入口。下表将每个公开工具列出一次。

<details>
<summary>按任务查看全部 49 个工具</summary>

| 任务 | 可调用的工具 |
| --- | --- |
| 诊断与文件 | `axure_status`、`axure_compatibility`、`axure_open_file`、`axure_save`、`axure_save_as`、`axure_undo`、`axure_redo` |
| 工程结构 | `axure_list_pages`、`axure_page_tree`、`axure_list_masters`、`axure_create_folder`、`axure_create_page`、`axure_rename_page`、`axure_move_page`、`axure_delete_page` |
| 页面与元件 | `axure_get_page`、`axure_render_page`、`axure_add_widget`、`axure_update_widget`、`axure_delete_widget`、`axure_copy_widget` |
| 样式与备注 | `axure_get_page_style`、`axure_style_page`、`axure_get_widget_style`、`axure_style_widget`、`axure_get_page_notes`、`axure_set_page_note`、`axure_get_widget_notes`、`axure_set_widget_note` |
| 布局与分组 | `axure_align`、`axure_distribute`、`axure_same_size`、`axure_z_order`、`axure_group`、`axure_group_add`、`axure_group_remove`、`axure_ungroup` |
| 内容与面板 | `axure_set_rich_text`、`axure_get_widget_image`、`axure_set_image`、`axure_set_table`、`axure_set_list_items`、`axure_panel_states`、`axure_add_panel_state` |
| 交互与校验 | `axure_get_interactions`、`axure_add_interaction`、`axure_add_native_cases`、`axure_batch_write`、`axure_verify_page` |

</details>

- **跨页返回**：列表和消息页都可以跳到同一个详情页。若希望用户回到实际入口，给返回按钮绑定 `native_back`。固定跳到列表页会让从消息页来的用户走错路径。
- **保存多页**：改完一页就保存并读回，再切换到下一页。`axure_save_as` 导出副本，当前打开的工程路径保持原值。直接调用 Windows Python 接口时，不支持 `save(all_pages=True)`。
- **交互验收**：`axure_render_page` 适合检查静态排版。点击、滑动、返回与等待顺序请在 F5 里实测。v1.0 在 Windows 原生预览中核对过 18 类动作的代表性路径，具体元件和参数组合见[实机验证记录](docs/VERIFICATION.md)。

## 常见问题

| 现象 | 处理办法 |
| --- | --- |
| 客户端看不到工具 | 核对 Python 版本和两个绝对路径，确认客户端以 STDIO 启动 `run_mcp.py`。重新加载 MCP 配置，检查客户端日志。 |
| Axure 已打开，MCP 仍连不上 | 普通启动的进程可能没有加载桥接。先保存手头工作，核对桥接和端口。需要重新启动时按[快速开始](#快速开始)打开测试副本。 |
| 版本检查拒绝访问 | 对照已验证的构建号，运行 `axure_compatibility`。不要用邻近版本的配置强行写入。 |
| 目标工程不匹配或存在阻塞对话框 | 查看 `axure_status`。保持目标实例里只有一个已完成加载的文档，处理弹窗并确认客户端指定的文件与实际工程相同。 |
| 页面或元件同名 | 页面使用 `page_id`，支持元件句柄的工具可使用 `widget_id`。分支交互使用唯一名称，需先处理重名。 |
| 写入超时或提示恢复不完整 | 暂停写入，用 `axure_get_page` 和 `axure_get_interactions` 检查实际内容，再决定补写、撤销或恢复备份。直接重发可能产生重复元件。 |

## 编辑边界与隐私

**先备份，再写入。** 部分工具会立即保存。批量写入失败时只清理可确认由本次新增的元件。表格缩减失败时会尝试恢复并检查原内容、样式及交互。关闭编辑器或断线后，内存中的恢复数据可能丢失。

- **复制与分组**：先核对父组，再跨组移动。动态面板和混合组需要完整读回。遇到 `native_paste_reconciled: true` 时同时检查 `undo_verified`。已验证真实插入后模拟异常的撤销和重做，历史索引异常仍难以稳定自然复现。
- **复杂内容**：表格读取与复制校验上限为 10,000 格，列表为 2,000 项。面板最多 200 个状态，嵌套深度最多 8 层，快照最多 2,000 个元件。超过限制或读回不完整时会拒绝操作。
- **本地数据**：桥接只监听本机回环地址。连接的 AI 客户端可以读取页面内容、备注和图片。请仅接入可信客户端，分享诊断信息前删去工程路径、进程信息、业务内容和凭据。

<details>
<summary>分组、图片与动作参数的具体限制</summary>

- 已验证 button、shape、textbox、textarea、image、table、droplist、listbox、dynamicpanel 组成的分组、嵌套组及组内成员复制。动态面板逐状态核对嵌套内容与常用设置；未列明类型的组成员仍提前拒绝。
- 加入组的来源需在页面根层；跨组移动先移出再加入。移出成员和解组按页面根层组处理，深层组需先移至根层。复制源名字重复时使用元件句柄，避免选错对象。
- 图片原位替换核对完整字节，失败时恢复并核对旧图。已验证同名、同长度和不同长度的 PNG；其他图片格式尚未逐项验收。
- 图片交互要求 `image_base64` 和 image 目标；样式交互要求非空 `style`；框架链接要求 inlineframe 目标及 `target_page_id`。树展开/收起要求已有原生树节点，未增加独立树创建入口。
- `move.value` 是 X 方向偏移；`rotate.value` 是顺时针角度；`resize.value` 设置高度，保持原宽度。样式交互支持 fill、text_color、border_color、border_width、corner_radius、font_size、opacity。透明度范围为 0–1；置顶与树展开标记使用 1/0。
- 层级调整支持 front/back/forward/backward，所选名字需唯一且具有同一父组。删除页面元件或组成员使用原生命令，并核对整棵删除子树；普通整组删除的撤销/重做已验证。

</details>

## 开发与版本

Windows 上的 49 个工具已做两轮实机调用。正式版交付包另经全工具检查、保存后重启、新进程读回和 F5 点击复测。Python 自动化测试共 223 项，C# 桥接测试另行运行。覆盖范围见[验证记录](docs/VERIFICATION.md)。

在源码根目录运行测试：

```powershell
python -m unittest discover -s tests
dotnet run --project tests/bridge/BridgeTests.csproj -c Release
```

- [更新日志](CHANGELOG.md) · [正式版验证记录](docs/VERIFICATION.md) · [版本适配](docs/COMPATIBILITY.md)
- [发布流程](docs/RELEASING.md) · [隐私检查](docs/PRIVACY.md) · [全部版本](https://github.com/319Rick/Axure-RP-MCP/releases)

这是基于 [KevinXu07/axure-rp-mcp](https://github.com/KevinXu07/axure-rp-mcp) 的 MIT 许可派生项目。本仓库聚焦 Windows 上的连接稳定性、版本检查、真实工程回归和清晰的迭代记录。上游版权与许可已保留，详见 [NOTICE](NOTICE.md) 和 [LICENSE](LICENSE)。本项目独立维护，与 Axure 官方无隶属关系。
