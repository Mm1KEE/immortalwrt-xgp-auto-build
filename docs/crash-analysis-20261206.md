# procd 2026-12-06 崩溃分析

## 结论

这次不是栈溢出、OOM 或硬件问题，而是 **`service_update_data()` 里的释放后使用（use-after-free）**：
它先把旧的 `s->data` 释放掉，随后调用 `service_data_trigger(&s->data_blob)`，而 `data_blob` 的
节点仍指向那块刚被释放的内存。`service_data_trigger()` 会对每个节点执行
`blobmsg_add_string(&b, "name", blobmsg_name(node->data))`，`blobmsg_name()` 从已释放的缓冲区里
取名字，`strlen()` 一读就命中未映射页。

上游在 2025-09-16 已修：`ace5f272e1 service: fix use-after-free on service data update`（把
`service_data_trigger()` 移到 `free(s->data)` 之前）。我们 pin 的 procd 是 2024-12-22 的
`42d3937`，不含这个修复。已回移为 `patches/procd/903-service-data-uaf.patch`。

## 证据

崩溃记录（`/opt/data/logs/procd-crash.log`）：

```
signo=11 code=1 addr=0xffffa49a5152 pc=0xffffa4ba0ff8 lr=0xaaaacf523754 sp=fp=0xffffd3c14430
procd 基址 0xaaaacf510000 → lr 偏移 0x13754，在 blobmsg_add_string 里 blr x1（-fno-plt 间接调用 strlen）之后
libc  基址 0xffffa4b3e000 → pc 偏移 0x62ff8，在 musl strlen 内
addr 8 字节未对齐，且落在两段匿名映射之间的空洞，说明传给 strlen 的指针本身已不可访问
```

时间线：`20:00:32 eth1 Link is Down` → wan/wg_69k_docker down 并重建 → `mwan3-hotplug` 连续触发 →
`20:00:34` 崩溃重启。9 天内 `eth1 Link is Down` 共 4 次，其中 3 次在 2 秒内崩溃，无 OOM/thermal/panic。

对应源码（pin 版本 `service/service.c:135`）：

```c
service_update_data(struct service *s, struct blob_attr *data)
{
        if (blob_attr_equal(s->data, data))
                return 0;

        free(s->data);                      /* 旧缓冲区在这里释放 */
        s->data = blob_memdup(data);
        ...
        service_data_trigger(&s->data_blob); /* 仍遍历指向旧缓冲区的节点 → UAF */
        blobmsg_list_free(&s->data_blob);
        blobmsg_list_fill(&s->data_blob, blobmsg_data(s->data), ...);
        service_data_trigger(&s->data_blob);
}
```

`service_data_trigger()`（`service/service.c:56`）里正是 `blobmsg_add_string(&b, "name",
blobmsg_name(node->data))`，与崩溃位置一致。

## 为什么和网口有关

接口事件期间 netifd / mwan3 / dnsmasq 等会对服务下发 `set_data`；只有 data 与旧值不同才会走到
`service_update_data()`，所以不是每次 ifdown 都崩（4 次里 3 次）。网口只是触发者，根因在 procd 的
生命周期管理。

## 本次改动

- 新增 `903-service-data-uaf.patch`：回移 `ace5f272e1`，trigger 先发、再释放旧数据。
- 离线测试增加顺序断言：`service_update_data()` 内 `service_data_trigger(&s->data_blob)` 必须出现在
  `free(s->data)` 之前。
- 901/902 保留：901 是另一条（trigger 释放）修复，902 修 respawn/watchdog 参数解析越界写。

## 仍未验证

- 这个补丁只做过 `git apply` 和离线断言，没有在真机/完整工具链下编译过（下一次镜像构建会真正编译）。
- 上游另有 `129b729f75 service: fix use-after-free in per-instance set_data handler`，但它依赖 pin
  之后才加入的 per-instance data 代码，`git apply` 不通过，不适用。
- 装上新构建并观察一段时间才能确认崩溃是否消失；期间仍可能暴露其他生命周期问题。

## 关于 Codex

两次调用都被 OpenAI 的 cyber 风险分类器中断（`turn.failed`），没有产出文件。它在被中断前给出的方向
（“service data 更新路径在释放底层存储后仍读取旧 blob 里的名字”）与本结论一致；具体代码定位、上游
提交比对和补丁回移由本地复核完成。
