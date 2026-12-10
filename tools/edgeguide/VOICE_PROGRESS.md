# EdgeGuide 实时联调记录：路线播报

## 当前状态

- 喇叭：MAX98357A，3.3 V 供电，三次低幅测试音发送成功，现场确认可听。原演示镜像已备份。
- 地图：独立票夹走现有 Photon / Valhalla；成都武侯祠 → 锦里，服务实际返回步行 243 米 / 3 分钟。
- 浏览器：Edge 实测 1280 / 390 像素均能实时查地点和规划；无横向溢出、未发现页面 JS 错误。
- 中文语音：本机 Windows 中文语音已生成有效 8 kHz U8 单声道数据，不需要第三方 TTS，也不播预录素材。
- 板端：候选版正在编译，尚无整句实机播放验收；不混入 PIC、BLE、GPS 或自动转向验收。

## 本机入口

Windows 票夹启动：`tools/edgeguide/Start-Voice.ps1`，默认仅监听 127.0.0.1:8768，不改原 R3 启动入口。CityNexus venv 需有 pyserial，或指定 `-IdfPython` 指向已装 pyserial 的 IDF Python。候选固件源码：`tools/edgeguide/firmware/esp32-voice-usb`，使用 ESP-IDF 5.5。初次烧录前保存原有 app 和分区信息；确认 MAX98357A 供电、共地以及 BCLK=GPIO16 / WS=GPIO17 / DIN=GPIO21。播放有独立按钮，不代替 PIC 确认；当前是 USB 串口方案。
