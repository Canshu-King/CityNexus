# EdgeGuide PIC R4.1 · 实体 K1 长按唤醒候选

- 基线：R3 完整功能候选（SHA-256 `B5E593409F80B219B1E0FFE29FF4E63A8735E067AF549DCA4DEBEAFC2C1FC6D8`），不是对正在运行的 D1 原地打补丁。D1 诊断 K1/4800、K2/1200 含义仍留在 D1 回退镜像（哈希 `5883BE8DF3361E2E684D1977B5DD5A21333CB1E82FBFDC2B5713DCEF4B50DF9F`）。R4.1 延续 R3 默认固定 1200 8N1；K2 保持该速率、清 L4 错误灯，不清旅程，不中断帧，不唤醒。
- K1 短按稳定释放才执行 R3 本地提醒确认；按住 800 ms 触发一次 WAKE，之后按多久都不重复，稳定释放才可下一次。双沿约 30 ms 消抖，短/长互斥；撞上 UART 会有调度延迟，但计时使用 PIC Timer1，非网页模拟。长按只生成人机交互事件，不替用户自动接单、改约或录音。
- 仍沿用 RE1 TX、RC0 RX、RE0 蜂鸣器和原 LED；与 R3 的 `31/32/33/34` 命令及 14 字节状态响应兼容。新增 `35`（要求 LEN=0）→ `36`（LEN=2，真实 WAKE 计数 LE16）。外层 D1 帧 `A5 5A LEN TYPE SEQ PAYLOAD CRC8`，CRC8 多项式 0x07 初值0，覆盖 LEN 至 PAYLOAD。SEQ 回显请求；PIC 不自发抢占串口。WAKE 计数 RAM 内保持，上电从0开始，65535 后回0。ESP 需基线首轮及会话去重，不能从重连首次读到的旧计数伪造按键。
- 编译：XC8 v3.10，3,369/8,192 Flash words、188/368 RAM；`build/pic_r41.hex` SHA-256 `D1DFA1C7AD8F22A1E04C9FAFE07844BA21002A9CBF9F0408C23F7183C3E19C59`。TCC 运行 `test_wake.c` 与 `test_journey_model.c` 同源业务/协议逻辑测试均通过。测试不代表物理 UART、板按键、程序器、网页或麦克风通过。
- 现场仅剩按现有板卡说明接当前不可用的兼容 PICkit 到 ICSP，经 MPLAB IPE 选 PIC16F877A、读取/备份并保存当前镜像、核对供电和目标后 Program + Verify 候选；换回原 D1 备用 HEX 可回退。PIC 要独立供电以测试离线提示。上电后勿再用 K2 切速；真人 K1 长按一次，等实际读到 `36` 后才显示唤醒，并查持按不重复、释放后第二次才产生下一序号。ESP 与网页应以 PIC 事件为源；若设备未刷、不认识命令、计数未变化或无 CRC/SEQ 匹配回包，保持未确认。
