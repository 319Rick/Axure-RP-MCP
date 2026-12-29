# Axure RP MCP

让支持 MCP 的 AI 客户端读取和编辑桌面 Axure RP 工程，使用 Axure 原生元件并保存为可编辑的 `.rp` 文件。

**Axure RP 11_MCP_v1.0** · 程序版本 `1.0.0` · 独立标签 `v1.0.0`

Windows 正式版支持 49 个 MCP 工具。新版修复了 Release 桥接查找和粘贴后重做层级问题，增加了表格失败恢复与复杂组复制检查。参考 [1.0 发布说明](docs/RELEASE_v1.0.md) 和[验证范围](docs/VERIFICATION.md)。

从两个入口打开同一详情时，`axure_add_interaction` 的 `native_back` 可返回实际来源。读回 `InitialVisible` 可核对初始隐藏状态，避免把编辑器临时显示的内容当成预览初始状态。

这是基于 [KevinXu07/axure-rp-mcp](https://github.com/KevinXu07/axure-rp-mcp) 的 MIT 许可派生项目。本仓库聚焦 Windows 上的连接稳定性、版本检查、真实工程回归和清晰的迭代记录。上游版权与许可已保留，详见 [NOTICE](NOTICE.md) 和 [LICENSE](LICENSE)。项目与 Axure 官方无隶属关系。


## Windows 原生分支交互

`axure_add_native_cases` 在已保存、已指定的测试副本上给一个具名元件新增一个事件。支持 `OnLoad`、`OnClick` 和动态面板的 `OnSwipeLeft`、`OnSwipeRight`。每次绑定最多四个有序分支，每个分支最多十二个动作。用 `equals` 或 `differs` 比较项目变量，最后一个无条件分支可作为默认路径。

先调用 `axure_list_pages` 取得页面 ID。下面的示例在向右滑动时将状态设为开启，并展示已启用提示。初次调用默认只检查目标、变量和事件冲突。将 `dry_run` 改为 `false` 才会写入。使用独立副本，指定目标文件，先建好面板和提示元件。

```json
{
  "page_id": "11111111-1111-1111-1111-111111111111",
  "widget": "exampleSwitch",
  "event": "OnSwipeRight",
  "variable": "ExampleAccess",
  "create_if_missing": true,
  "dry_run": true,
  "cases": [
    {
      "when": {"differs": "1"},
      "actions": [
        {"action": "assign", "value": "1"},
        {"action": "show", "target": "exampleEnabled"}
      ]
    }
  ]
}
```

变量取值为字符串 `0`、`1`、`2`，新建变量初值为 `0`。开关可用 `0` 表示初始关闭、`1` 表示开启、`2` 表示已关闭。原生动作还支持隐藏、水平位移和当前窗口跳转。已有同名事件会被拒绝。每次写入后检查分支及动作数量并保存。部分写入失败时先检查副本再决定是否重试。建议保存后重启编辑器并重新生成预览，核实新变量及条件。变量适用于演示会话，实际产品应在服务端重新判断权限。


## 可以做什么

- 读取页面树、元件、样式、备注和交互数据。
- 样式颜色保留原有 RGB 字段，并补充 FillARGB、ForeGroundFillARGB、BorderFillARGB，支持保留透明度的读写重建。
- 创建、修改、删除页面和原生元件；调整文字、几何、颜色、字体和圆角。
- 操作分组、列表、表格、动态面板状态、图片及部分交互。
- 保存、另存、原生截图渲染，并通过重新加载核对结果。
- 检查运行版本、必要接口签名、当前文档和阻塞对话框。

Windows 当前提供 **49 个 MCP 工具**和 **17 类独立元件创建入口**。这表示接口数量，不代表所有参数组合均已完成真实回归。Windows 实机完成两轮全工具调用和保存重启抽查，详见[验证记录](docs/VERIFICATION.md)。

## v1.0 验证环境

| 项目 | 范围 |
| --- | --- |
| 桌面平台 | Windows |
| Axure RP | **11.0.0.4150** |
| Axure 内置运行时 | .NET / CLR **10.0.10** |
| Python | 3.10+，标准库运行；本机真实回归使用 3.14 |
| 桥接 | `net10.0`，构建源码需要 .NET 10 SDK |

未知 Axure 版本会在访问文档模型前被阻断，仍可执行 `axure_compatibility` 诊断。**版本兼容配置不等于未知版本自动可用**。源代码保留上游 Mac 适配器，但本首版不宣称已完成 Mac 的真实回归。

## 快速开始

1. 安装并正常激活 Axure RP，准备一个可写的 `.rp` 工程，先用副本试用。
2. 从 Releases 下载 Windows 包，或克隆源码后构建桥接：

   ```powershell
   dotnet build bridge/AxureBridge.csproj -c Release -f net10.0 -p:TargetFrameworks=net10.0
   ```

3. 在项目目录启动带桥接的 Axure。替换为本机真实路径：

   ```powershell
   python start_axure.py --exe "<AXURE_EXECUTABLE>" --file "<WORKING_COPY.rp>" --port 41999
   ```

   使用 Windows 发布包时会选择其中的 `bridge/dist/net10.0/AxureBridge.dll`。使用源码时可自动识别 Debug 和 Release 构建。若有多个适用的 DLL，启动器选用修改时间最新的文件。可通过 `AXURE_BRIDGE_DLL` 指定单个 DLL。已有桥接时，指定端口和工程必须匹配；不会偷偷替换另一个已打开的工程。

4. 在 MCP 客户端添加 STDIO 服务。例如把本仓库解压到 `<PROJECT_DIRECTORY>`：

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

   需要按实际 Python 安装位置调整 `command`。Codex 使用 TOML 配置时参见 [配置示例](examples/codex-config.toml)。

   将 `AXURE_EXPECTED_FILE` 替换为测试副本的绝对路径。配置后，普通工具会在处理前核对当前工程；不匹配时拒绝执行，`axure_open_file` 也不能切换到其他路径。`axure_status` 保留诊断能力，通过 `target.configured` 和 `target.matches` 报告状态。未设置该变量时保留原有行为；空值或相对路径会报错。

5. 先调用 `axure_compatibility` 和 `axure_status`，确认版本、PID、文档路径和 `blocking_dialogs`，再让 AI 编辑。也可执行只读诊断：

   ```powershell
   python tools/doctor.py --port 41999 --file "<WORKING_COPY.rp>"
   ```

## 批量写入和重开校验

在独立工作副本上设置 `AXURE_EXPECTED_FILE` 并核对工程。指定唯一页面，先预检，再将 `dry_run` 改为 `false` 写入。

```json
{
  "page_name": "Demo",
  "dry_run": true,
  "widgets": [
    {"kind":"button","name":"backButton","text":"返回","x":24,"y":24,"width":90,"height":40,
     "actions":[{"action":"native_back"}]},
    {"kind":"shape","name":"hint","text":"已记录","x":24,"y":80,"width":160,"height":36,"visible":false}
  ]
}
```

用 `axure_verify_page` 核对同一页面时，移除 `dry_run`。例如下列请求只关心原生返回和初始可见性，结果中的 `ok` 为 `false` 时查看 `mismatches`。

```json
{"page_name":"Demo","widgets":[{"name":"backButton","actions":[{"action":"native_back"}]},{"name":"hint","visible":false}]}
```

Windows 版的批量写入和页面校验可额外指定 `style.padding`（左、上、右、下四个数值）、`style.align`（`left`、`center`、`right`）、`style.valign`（`top`、`middle`、`bottom`）与 `style.bold`（布尔值）。示例为 `"style": {"padding": [16, 0, 16, 0], "align": "left", "valign": "middle", "bold": true}`。偏差会按边报告，例如 `style.PaddingRight`。

每次只追加一页的 1–60 个新元件。写入失败可能留下部分编辑，先检查当前工作副本，切勿直接重发。该调用不提供事务回滚。已存在元件请用原有单元件编辑工具。

## v0.3 主要改进

| 改进 | 实际行为 |
| --- | --- |
| 版本隔离 | 关键符号放入独立配置，访问文档前核对 13 项接口契约 |
| 正确进程发现 | 跳过 Axure 官方 `mcpserver` 子进程，避免其覆盖编辑器连接记录 |
| 端口与工程匹配 | 显式端口不跟随其他实例；启动器拒绝复用错误工程 |
| 连线 | 初始化线段及端点缓存，移动缩放后同步绝对端点 |
| 富文本 | 使用原生模型 setter，使内容读取和渲染文字一致 |
| 检查式复制 | 含组页面可复制根层元件；已观察到的部分粘贴失败经核对后收尾，核对失败回滚本次新增副本 |
| 分组与复制 | 使用原生分组；粘贴前清空旧选择；逐项核对嵌套副本并在失败时从叶子到组回滚；移出与解组保留原对象 |
| 启动可见性 | 状态工具报告阻塞对话框，MCP 默认不隐式启动历史文件 |

## 当前限制

- v0.3 已验证 button、shape、textbox、textarea、image、table、droplist、listbox、dynamicpanel 组成的分组、嵌套组及组内成员复制。动态面板逐状态核对嵌套内容与常用设置；未列明类型的组成员仍提前拒绝。v0.2 发布包仅支持前四类简单元件的组复制。
- 加入组的来源需在页面根层；跨组移动先移出再加入。移出成员和解组按页面根层组处理，深层组需先移至根层。复制源名字重复时使用元件句柄，避免选错对象。
- Windows 会先核对粘贴目标层级。遇到已知的插入后索引异常时，只有完整读回的受支持副本才会保留。若需从错误的目标组中移出副本，仅支持 button、shape、textbox、textarea。
- 工具返回 `native_paste_reconciled: true` 时，检查 `undo_verified`。已在隔离副本上验证真实插入后模拟索引异常时的撤销与重做。工具不会为试验撤销栈而改变当前工程。
- 文本内链接需要富文本宿主，不能作为独立元件创建。
- v0.3 的图片原位替换核对完整字节，失败时恢复并核对旧图。已验证同名、同长度和不同长度的 PNG；其他图片格式尚未逐项验收。v0.2 发布包仍保留旧行为。
- 表格读取和复制校验上限为 10000 个单元格，列表上限为 2000 项；每个面板最多 200 个状态，嵌套深度最多 8 层，面板快照共最多 2000 个元件。超过上限或读回不完整时拒绝。表格更新出现异常时会尝试恢复并验证原数据。若提示恢复不完整，应先检查副本。程序崩溃或桥接断开后，需要从保存的文件恢复。
- Windows 版已在 F5 预览中核对 18 类交互动作的代表性路径，包括原生返回。图片交互要求 `image_base64` 和 image 目标；样式交互要求非空 `style`；框架链接要求 inlineframe 目标及 `target_page_id`。树展开/收起要求已有原生树节点，未增加独立树创建入口。
- `move.value` 是 X 方向偏移；`rotate.value` 是顺时针角度；`resize.value` 设置高度，保持原宽度。样式交互支持 fill、text_color、border_color、border_width、corner_radius、font_size、opacity。透明度范围为 0–1；置顶与树展开标记使用 1/0。
- 层级调整支持 front/back/forward/backward，所选名字需唯一且具有同一父组。删除页面元件或组成员使用原生命令，并核对整棵删除子树；普通整组删除的撤销/重做已验证。
- 启动器检测到桥接不等于目标工程已加载；恢复提示等对话框需要先处理，不能仅凭端口在线开始写入。
- Windows 检测到多个未关闭文档或文档尚未加载时拒绝选择。目标工程检查在工具开始前执行，不会锁住用户界面；操作期间不要手动切换工程。`axure_save_as` 仍会导出副本，不改变当前工程路径。

桥接只监听回环地址。它能操作本机 Axure，不是带账户隔离的远程服务，请保持本地使用。发布包不包含 Axure 软件、厂商 DLL、反编译产物或业务原型。

## 版本与后续迭代

- [CHANGELOG.md](CHANGELOG.md)：每个版本的新增、修复、行为变化、限制和验证结果。
- [版本适配流程](docs/COMPATIBILITY.md)：先适配、在副本上回归、保存并重新加载，再列为已验证版本。
- [发布流程](docs/RELEASING.md)：版本号、发布标题、标签和差异说明规范。
- [上传前隐私检查](docs/PRIVACY.md)：文件清单、历史记录、压缩包与二进制元数据审核要求。

后续发布使用递增标签和独立 Release，不覆盖首版资产；升级说明会明确说明相较上一版的新功能、修复与行为差异。

后续补丁使用独立标签，保留已发布版本。新环境通过兼容性检查、真实读写与重启验证后再纳入支持范围。
