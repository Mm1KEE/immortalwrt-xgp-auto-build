# XGP procd 崩溃取证与单包构建

## 范围和基线

- 固件分支：`xgp-24.10-wireguard`；原机器构建仓库参考提交 `9614a48ef63519596e6b6db411f4a274f9108ca6`。
- ImmortalWrt 固定 `8f6bf3907696dc7de78d1da5e25e0fda223497e8`。
- procd 源码固定 `42d3937654508b04da64969f9d764ac2ec411904`，包版本改为 `2024.12.22~42d39376-r1.forensics1`。
- 目标 `rockchip/armv8`、`aarch64_generic`、musl 1.2.5、GCC 13.3.0。
- 核对 libc 发布号、libubox/libubus ABI、udebug、json-c 等核心源版本与关键目标/加固配置；不满足就停止。不是任意 SDK 或跨固件兼容承诺。
- 同包附带三个小回移（对 `42d3937` 原文 `git apply` 已验）：
  - `901-service-trigger-free`：`89452657`，服务删除时立即清 trigger，避免 ifdown 期间触发器打回已删除的服务。
  - `902-instance-param-type-guards`：`2630deeb` + `a68677a6`，respawn/watchdog 数组里非字符串条目直接跳过；原代码在 `i >= 3` 时会对非字符串条目越界写 `vals[i]`。
  - `903-service-data-uaf`：`ace5f272e1`，service data 更新时先把 trigger 发完再释放旧 `s->data`。原顺序是先 `free(s->data)` 再 `service_data_trigger(&s->data_blob)`，而 blob 列表里的节点仍指向刚释放的缓冲区，`blobmsg_name()` 读出来就是悬空字符串——2026-12-06 的崩溃（`strlen` 收到未映射指针）正落在 `service_data_trigger` 这条路径上。
  - 未回移 `faa5fc05`（stdio fd 泄漏）、`1bf77097`（valid 标记）、PR #68（cgroup 排空期二次 delete）：它们依赖 pinned 之后才有的代码，原文 apply 不通过。
- 回移只做了 apply 与语法级验证，没有在真机或完整工具链下编译过。

## 崩溃时记录什么

只处理 procd 原先已有的 SIGSEGV / SIGBUS 崩溃路径；正常 reboot 不会生成这种崩溃记录。没有改变正常关机逻辑。

记录 `signo`、`si_code`、故障地址和 ARM64 `PC/LR/SP/FP/PSTATE`，以及最多约 16 KiB 的 `/proc/self/maps`。这不是完整调用栈或 core dump，也不是每次重启前的整机状态快照。

日志标记保持原样：`signal_crash` 仍先调 `ERROR("Rebooting as procd has crashed")`，`do_reboot` 仍打 `LOG("reboot")` 并 `fflush(stderr)`；证据正文里也带同一句。宿主日志和以往事故报告都用这两行判定崩溃重启。

**为什么非改 procd 不可**：arm64 内核默认 `show_unhandled_signals = 0`（`arch/arm64/kernel/traps.c:150`），且打印还要求 `unhandled_signal()` 为真（同文件 `:251`）；procd 自己装了 SIGSEGV/SIGBUS handler，两道门都过不了。本机实测该 sysctl 为 0，容器里人为触发空指针后 `host-messages.log` 也没有任何 segfault 行。所以外部监控拿不到故障地址，只能拿到崩溃前的 RSS/fd/日志。

信号处理不使用 malloc、stdio 格式化、堆栈回溯、fork 或 shell；使用固定缓冲区与有界 read/write 重试。备用信号栈 64 KiB；初始化失败保留原栈；重复进入崩溃处理时直接请求原有重启。普通崩溃尾部仍为 `sync(); sleep(2); reboot(RB_AUTOBOOT);`。

### 落盘与局限

首选宿主既有文件：

```text
/mnt/ssd0/hermes_arm64/logs/procd-crash.log
```

对应容器 `/opt/data/logs/procd-crash.log`。崩溃时才打开文件，适应 SSD 在 PID 1 启动后才挂载；不在崩溃处理里创建目录或文件。检查 `/mnt/ssd0` 与 `/mnt` 的设备不同、目录组件不跟随符号链接、目标为同设备上的普通文件。文件缺失或挂载检查不通过则回落 `/dev/kmsg`；首段写入失败也尝试回落。日志本身不含令牌或配置正文，但地址与文件路径仍是敏感诊断资料，不应公开散发。

**第一次使用前，人在宿主确认 `/mnt/ssd0` 确实已挂载且 logs 目录正确，再准备这个文件：**

```sh
mountpoint -q /mnt/ssd0 || exit 1
test -d /mnt/ssd0/hermes_arm64/logs || exit 1
test ! -L /mnt/ssd0/hermes_arm64/logs/procd-crash.log || exit 1
(umask 077; touch /mnt/ssd0/hermes_arm64/logs/procd-crash.log)
chown root:root /mnt/ssd0/hermes_arm64/logs/procd-crash.log
chmod 0644 /mnt/ssd0/hermes_arm64/logs/procd-crash.log
```

`touch` 不清空已有记录；若宿主没有 mountpoint，先用管理界面确认挂载，不跳过检查盲跑。可由用户按需要限制日志读取权限；0644 便于容器读取。

**可选 core dump（默认关闭）**：崩溃时若存在 `/mnt/ssd0/hermes_arm64/logs/procd-core-enable`，写完寄存器后会 `setrlimit(RLIMIT_CORE, ∞)`、把信号复位为 `SIG_DFL` 并重新 `raise()`，让内核按 `core_pattern` 落 core。代价与前提：
- 需要宿主把 `kernel.core_pattern` 指到 SSD 上的普通文件路径；指向管道或不可写路径就只剩重启。
- PID 1 退出后由内核接管重启，不再走 `sync()/sleep(2)`；core 可能几十 MB。
- 这个标记文件不存在时行为与之前完全一致，只是寄存器 + maps。

**不保证每次必定持久化。** O_NONBLOCK 不会让普通磁盘 I/O 变成有截止时间的操作；磁盘卡死、文件系统故障、断电或严重内存损坏仍可阻塞或丢记录。备用 `/dev/kmsg` 在本机重启后也不天然保存，依赖已有持久日志链路，不能视为 pstore。此补丁没有增加常驻轮询，也没有承诺抓到日志之外的内存责任进程。

## 手动单包 Actions

新入口名为 **Build diagnostic package (manual only)**，只接受 `procd`，没有 schedule、push、PR 自动触发，没有 Release、安装或重启步骤。

1. 先将补丁 PR 合入 `xgp-24.10-wireguard`。
2. 仓库默认分支是 `main`。还需将“仅添加 workflow 入口”的配套 PR 合入 main，新入口才能在 Actions UI 正常被发现。
3. Actions 选择该入口，Run workflow，参数 procd。
4. workflow 无论 UI 选择哪个分支，都显式 checkout `xgp-24.10-wireguard`，不是从 main 构建固件。

**当前状态：这条路跑不通，不要再当成可用入口。** 2026-11-30 的真实运行（run 46420649577，38 分钟后失败）在 `package/system/procd/compile` 阶段编到了设备默认包 `kmod-gpio-button-hotplug`，报 `No rule to make target '.../linux-6.6.119/.config'`：rockchip 的 `DEFAULT_PACKAGES` 无条件带这个 kmod（`target/linux/rockchip/Makefile:18`），`make defconfig` 会把它重新选上；而内核 `.config` 只在 kernel configure 阶段生成，`tools/install`+`toolchain/install` 不会生成。要么补内核准备阶段（工时接近整机），要么改用整镜像产物；现阶段请用下面的完整固件流程。

构建只执行 `tools/install`、`toolchain/install`、`package/system/procd/compile` 及其 make 依赖，不生成固件镜像。核心依赖来自同一固定源码树，不更新或安装外部 feeds；原固件所有 feeds 无法据包版本完全还原，因此不宣称复现整张旧镜像。首次构建仍需工具链，可能很慢，没有预热缓存或几分钟完成的保证。

成功 artifact 包括：

- procd IPK、包内实际 `procd.packaged`、同次构建的 `procd.unstripped`。
- `package-control.txt`、`procd-readelf.txt`、`code-match.json`。
- 实际配置、固定源码版本、feeds 策略/实际提交、补丁、build.log 和 SHA-256 清单。

对包版本、架构、依赖 ABI、DWARF/symtab 以及 IPK 与未剥离文件的可执行 PT_LOAD 地址/字节布局做检查。GNU strip 改写的 ELF section-table 描述字段会规范化后比较；不是把两个文件全字节哈希当成相同。产物缺失、符号不匹配或不含 DWARF 均失败。失败时仍上传已有日志；出现 artifact 不代表构建成功，需检查 Actions 结果和 metadata 状态。

## 完整固件 workflow

原整镜像流程保留两次构建与发布方式，prepare 阶段应用同一补丁。`xgp.config` 启用 `CONFIG_DEBUG=y`，改用 GNU strip：构建目录保留调试信息，安装包仍剥离符号，不把未剥离大文件装进固件。可能增加构建时间/空间，GNU strip 与 sstrip 的固件尺寸也可能不同。

在普通镜像和 iStore 镜像各自构建结束后、下一次构建覆盖符号前，收集并验证对应 IPK/符号，分别形成 `procd-forensics-base.tar.gz` 和 `procd-forensics-istore.tar.gz`，跟随现有 Release 资产发布。不要混用两次构建的符号。现有定时触发规则没有在此补丁中修改；定时使用默认分支的规则，不能把“手动单包”与“旧整镜像自动构建”混为一谈。

## 安装、验收和回滚边界

本 PR 不在宿主安装软件，也不触发真实崩溃。用户选择安装经过检查的 IPK，或刷入新固件，均需自行安排维护窗口及可用 KVM/恢复路径。IPK 安装之前还应复核当时机器的版本、架构、依赖以及包内文件清单，保留原固件/原包与恢复手段；不要因为来源固定就跳过检查，不要用强制忽略依赖安装。

具体要过的三道坎：
- **依赖 ABI**：比对 IPK 的 `Depends`（libubox20240329 / libubus20250102 / libjson-c5 / libudebug）与机上已装版本。不一致就说明不是同源构建，不要装。
- **签名**：`xgp.config` 开了 `CONFIG_SIGNED_PACKAGES`/`CONFIG_SIGNATURE_CHECK`，本地未签名 IPK 可能被 opkg 拒；先跑一次 `opkg install --noaction <ipk>` 看报错，不要盲装。
- **安装后先不重启**：确认 `/overlay/upper/sbin/procd` 已存在、`readelf -d`/`ldd` 无缺失，再把新 procd 以非 PID 1 身份跑几秒（`procd_signal()` 在 `getpid()!=1` 时直接返回），确认不崩、不缺库，然后才整机重启。

安装新版文件不会替换已经运行的 PID 1；需要一次**整机重启**才生效，不能用普通服务 restart，也不要向 PID 1 发送测试信号。开机后核对安装包版本及 `/proc/1/exe` 对应的实际程序、日志目标和挂载状态。离线测试不等于真实崩溃落盘验收。

回滚需恢复原包/固件并再次整机启动，同样必须保有远程恢复能力。不能保证一个启动失败的 PID 1 还能通过 Hermes 自救。

## 地址怎么定位

必须保存与实际运行包匹配的 `procd.unstripped`、`procd.packaged`、元数据和 maps。procd 是 PIE，不能直接拿 ASLR 后的绝对 PC 喂 addr2line。

- 在 maps 找 PC 所在映射，用 `procd-readelf.txt` 中对应 PT_LOAD 的页对齐 `p_vaddr/p_offset` 计算装载偏移。
- 通常同一个程序的 offset=0 映射可确定 load bias；严格以 ELF 段和系统页大小对齐为准。符号地址 = 运行时 PC − load bias。
- 用目标工具链的 `aarch64-openwrt-linux-musl-addr2line -f -C -e procd.unstripped <符号地址>` 定位；LR 的返回点分析需结合反汇编，不能盲目当故障指令。
- 如果 PC 落在共享库，procd 符号不够；还需保存/取得同次构建库文件及其匹配调试符号。此流程只打包 procd 符号，不能据此声称覆盖所有依赖库崩溃。

## 已执行的离线验收

入口：`python3 -m unittest discover -s tests -v`。

- 真实 pinned signal.c 上 `git apply --check` 与应用补丁。
- C harness 测试格式化、短写/EINTR、输出边界、SSD 缺失/同设备/组件异常回退、备用栈注册、重启尾部及重入。harness 替换 syscall，不运行真实 reboot，不运行 PID 1。
- ARM64 glibc 交叉编译实际补丁代码；musl 1.2.5 ARM64 原头文件单独编译 ABI 字段探针。
- 真实 AArch64 ELF/strip 的 IPK 单元夹具用于验证地址布局匹配、错误 ABI 和缺失 DWARF 拒绝；夹具不是固件产物。
- 固定上游实际 Makefile 的来源版本核对、shell 语法、git diff 检查、actionlint（关闭外部 shellcheck/pyflakes 集成）。

完整 OpenWrt musl 工具链/IPK/镜像编译、Actions 运行、安装、开机和真实故障持久化均待验，不伪称已完成。
