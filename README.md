# Axure RP MCP

让支持 MCP 的 AI 客户端读取和编辑桌面 Axure RP 工程，使用 Axure 原生元件并保存为可编辑的 `.rp` 文件。

**本版：Axure RP 11_MCP_v0.2** · 程序版本 `0.2.0` · 发布标签 `v0.2.0`

相比 v0.1，本版增加目标工程检查、旧缓存清理，以及经过完整子树校验的简单元件整组 / 组内复制；分组增删与解组也修复了对象重复问题。首版保留独立标签与附件；完整差异见 [v0.2 发布说明](docs/RELEASE_v0.2.md)。

这是基于 [KevinXu07/axure-rp-mcp](https://github.com/KevinXu07/axure-rp-mcp) 的 MIT 许可派生项目。本仓库聚焦 Windows 上的连接稳定性、版本检查、真实工程回归和清晰的迭代记录。上游版权与许可已保留，详见 [NOTICE](NOTICE.md) 和 [LICENSE](LICENSE)。项目与 Axure 官方无隶属关系。

## 可以做什么

- 读取页面树、元件、样式、备注和交互数据。
- 创建、修改、删除页面和原生元件；调整文字、几何、颜色、字体和圆角。
- 操作分组、列表、表格、动态面板状态、图片及部分交互。
- 保存、另存、原生截图渲染，并通过重新加载核对结果。
- 检查运行版本、必要接口签名、当前文档和阻塞对话框。

Windows 当前提供 **46 个 MCP 工具**和 **17 类独立元件创建入口**。这表示接口数量，不代表所有参数组合均已完成真实回归。具体范围见 [验证说明](docs/VERIFICATION.md)。

## v0.2 已验证环境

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

   使用 Windows 发布包时会选择其中的 `bridge/dist/net10.0/AxureBridge.dll`。使用源码时会选择构建产物。已有桥接时，指定端口和工程必须匹配；不会偷偷替换另一个已打开的工程。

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

## 本版重点改进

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

- v0.2 已验证包含 button、shape、textbox、textarea 的整组、嵌套组及组内成员复制；含表格、图片、动态面板等复杂子对象的组仍提前拒绝复制。v0.1.0 保留原有限制。
- 加入组的来源需在页面根层；跨组移动先移出再加入。移出成员和解组按页面根层组处理，深层组需先移至根层。复制源名字重复时使用元件句柄，避免选错对象。
- 对原生粘贴错误的收尾只开放给 button、shape、textbox、textarea。其他复杂元件若未正常完成，会回滚并报错。
- 经收尾的副本会返回 `native_paste_reconciled: true`；这条路径的原生撤销尚未验证，不宣称支持。
- 文本内链接需要富文本宿主，不能作为独立元件创建。
- Windows 图片赋值仍有上游限制：优先对新 ImageBox 首次设置；原位替换不在首版验证范围。
- 交互数据保存与读回已验证，未在浏览器中逐项执行全部运行时行为。
- 启动器检测到桥接不等于目标工程已加载；恢复提示等对话框需要先处理，不能仅凭端口在线开始写入。
- Windows 检测到多个未关闭文档或文档尚未加载时拒绝选择。目标工程检查在工具开始前执行，不会锁住用户界面；操作期间不要手动切换工程。`axure_save_as` 仍会导出副本，不改变当前工程路径。

桥接只监听回环地址。它能操作本机 Axure，不是带账户隔离的远程服务，请保持本地使用。发布包不包含 Axure 软件、厂商 DLL、反编译产物或业务原型。

## 版本与后续迭代

- [CHANGELOG.md](CHANGELOG.md)：每个版本的新增、修复、行为变化、限制和验证结果。
- [版本适配流程](docs/COMPATIBILITY.md)：先适配、在副本上回归、保存并重新加载，再列为已验证版本。
- [发布流程](docs/RELEASING.md)：版本号、发布标题、标签和差异说明规范。
- [上传前隐私检查](docs/PRIVACY.md)：文件清单、历史记录、压缩包与二进制元数据审核要求。

后续发布使用递增标签和独立 Release，不覆盖首版资产；升级说明会明确说明相较上一版的新功能、修复与行为差异。

当前仍按 `0.x` 迭代。只有明确支持环境内的公开功能矩阵完成真实操作、保存重启和相关交互验证，已知功能缺口关闭后，才发布 `1.0.0`。
