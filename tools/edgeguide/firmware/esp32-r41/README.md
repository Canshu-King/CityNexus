# EdgeGuide ESP32-S3 R4.1 候选

该工程从已完成实机语音播报的 Voice USB 版和 R3 业务固件分层移植。默认上电仍是旧 Voice/D1 模式：不自动启用 PIC 新指令，不自动打开麦克风，不改接线。未打开 COM6、未烧录。PIC/录音/罗盘真机结果须另验。

## 同一 COM6，115200 / 8N1

旧 ASCII VOICE? / VOICE BEGIN / VOICE DATA / VOICE PLAY 协议与 I2S 参数保持原样。旧 TRIP 和 D1 诊断仍由旧模式处理；旧 TRIP ACK 不证明 PIC 应用。JSON 与原 ASCII 共用同一个读写进程；其他进程不得占用 COM6。JSON 仅 V1，单行 LF，上限 2048 字节，id 1–80 字符，仅字母、数字、下划线、连字符。

- get_capabilities → capabilities，record/compass 表示有协议，不能当作设备实际在线。
- record_start：ms 整数，500–4000，返回 record_started。仅该命令会开麦。在相同 id/ms 下重复 start 幂等。最大约 128 KB，内存不足显式报错。
- record_status：同一 id 返回 recording / ready / error；ready 返回 bytes、rate=16000、format=pcm_s16le；仅保留 RAM 最多 90 秒。
- record_chunk：同一 id + 偶数 byte offset，返回 768 字节以内的 Base64、offset / bytes / eof。可按原 offset 重试；不在后台推送录音数据。最多约 167 块。
- record_release → record_released；用于停止采集或清除缓存。空闲时停 I2S RX 并删除通道；播放不与录音重叠。INMP441 I2S0：BCLK=9、WS=10、DATA=11，沿用已验证 LEFT 声道。
- get_compass → compass：GPIO8/18、I2C 100 kHz，须真实读取 QMC5883P 芯片 ID 0x80、DRDY 和 X/Y/Z，拒绝溢出、无信号、错型号，绝不返回假的 0°。heading_deg 是未校准的水平分量粗方向，calibrated=false，不是导航航向或真北。寄存器基于 [QST QMC5883P Rev E 手册](https://www.qstcorp.com/upload/pdf/202512/2C939E5AA0704285BC3BE71132B8629B.pdf)。
- wake_enable：显式由 host 传 enabled:true 切换到新 PIC 模式，回 wake_enabled；仅表示 ESP 切换，不证明 PIC 支持。默认关闭，旧 PIC 不需要发送。enabled:false 恢复旧 UART 到 4800 并关闭 OE；若存在业务命令、诊断或测线占用则拒绝切换。
- 新 PIC 模式：GPIO39 RX、40 TX、38 OE，1200 8N1，半双工控制交易。一侧轮询 0x35，PIC 返回 0x36 / LEN=2 / LE16 长按计数；第一份合法帧仅作基线并发布 wake_state.ready=true，之后匹配 CRC 和 SEQ 的计数增长才发 event action=WAKE source=pic；不自动开麦。旧帧、重传、CRC 错及超时不产生唤醒。
- 新 PIC 模式仍可用 R3 NDJSON get_status / sync_journey 和语音播报。业务 ACK 规则保持不变：PIC 真实应用、匹配 CRC/SEQ/tag 才返回 pic_applied=true。返回失败时不可拿旧 TRIP ACK 充当通过。网关为旅程写入 sent_at_epoch_s。
- 恢复与烧录：无自动烧录。默认行为和旧语音验证尽可能保持，但实物安装前仍需保存同一台设备当前 app 读回镜像及其校验，确保能够回退。没有 PIC R4.1 实体固件时仍可分开验录音/罗盘/播报，WAKE 只能标待真机。

使用 ESP-IDF 5.5.1 和现有 16MB DIO / 80MHz SDK 配置：idf.py reconfigure 后运行 cmake --build build --parallel 2。tests/test_pic_wake.c 以真实 pic_business.c 在主机硬件替身上验证 CRC/SEQ、首次基线、重复、旧帧和掉线。它不证明实体 K1 或传感器工作。
