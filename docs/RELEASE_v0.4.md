# Axure RP 11_MCP_v0.4

版本 `0.4.0`，标签 `v0.4.0`。Windows 现提供 48 个 MCP 工具，新增两项。旧版标签、发行说明和附件独立保留。

## 返回和初始隐藏

- 对 `axure_add_interaction` 使用 `action: "native_back"`，或把该动作放入 `actions`。使用当前窗口，省略目标页。先从 A 到详情，再从 B 到同一详情，点返回应各自回到 A 和 B。没有访问历史时请自行设置明确的业务入口。
- `visible` 写入持久化样式和编辑器状态。检查页面启动时的显隐请使用 `InitialVisible`。编辑器中的 `Visible` 可能因编辑状态不同而变化。

## 一次写入，再独立校验

1. 仅在已保存的测试副本中操作，按 README 配置 `AXURE_EXPECTED_FILE`。用唯一的 `page_name` 或 `page_id` 指定一页。使用 `axure_batch_write` 的 `dry_run: true` 先检查输入、同名冲突、页面与元件引用。
2. 删除预检标记或设置为 false。每批追加 1–60 个非重名元件，支持 shape、button、textbox、textarea。填写 name、kind、x、y、width、height，按需写入 text、visible、style 和 actions。先创建全部元件，再绑定引用，允许引用批内排在后面的元件。
3. 样式支持填充、文字颜色、边框色、边框宽度、圆角与字号。颜色使用 #RRGGBB 或 #AARRGGBB。每个元件最多 12 个有序 OnClick 动作：native_back、navigate、wait、show_hide。导航放在末尾，跳转目标提供页面 UUID，显示隐藏使用同批目标名称。
4. 写入时校验通过后保存一次。用 `axure_verify_page` 传入相同的页面与 widgets，移除 dry_run。每行仅 name 必填，按显式给出的字段断言。默认允许其他元件，`exact: true` 额外比对元件总数。不一致时返回 `ok: false` 及 `mismatches`；检查工具本身不保存文件。需要验证落盘时，请先重开工程再检查。

批量调用不会覆盖同名元件或清空页面。失败时可能残留部分修改，保存异常也可能存在不确定结果。检查副本后再重试。读回在当前页面模型中进行，不替代浏览器实点、重启验证或视觉检查。

## 验证范围

- Python 自动化测试 182 项。Windows 匿名副本通过 MCP 标准输入输出验证预检、批量创建、原生返回、先显示后等待再跳转、样式与初始隐藏读回、重开复验和错误预期拦截。
- 本版复用已审核的 Windows 桥接组件，变化集中在 Python 层。Windows 新能力未作为 Mac 功能公布。其他版本和完整参数矩阵仍待扩展验证，继续按 0.x 迭代。
- 升级请重启 MCP 客户端并刷新工具清单；旧单元件工具仍可使用。

## 下载

- `Axure-RP-MCP_Source_v0.4.zip`：公开源码及测试。
- `Axure-RP-MCP_Windows_v0.4.zip`：相同源码及已审核的 Windows 桥接 DLL，需自行安装 Axure RP。
- `SHA256SUMS.txt`：两个 ZIP 的 SHA-256 校验值。
