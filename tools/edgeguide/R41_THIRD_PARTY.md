# R4.1 语音第三方组件与本地测试来源

- [Sherpa-ONNX](https://github.com/k2-fsa/sherpa-onnx/tree/v1.12.40) 1.12.40，Apache-2.0。SenseVoice 采用 [Sherpa 官方 int8 导出 2024-07-17](https://k2-fsa.github.io/sherpa/onnx/sense-voice/pretrained.html)；下载归档 SHA-256：`7D1EFA2138A65B0B488DF37F8B89E3D91A60676E416F515B952358D83DFD347E`。官方包 LICENSE 指向 [FunASR 模型许可](https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE)，不可把代码的 Apache 或 MIT 直接套给权重。权重不随仓库分发。
- [Vosk](https://github.com/alphacep/vosk-api) 0.3.45 作为本地备用；[中文小模型 0.22](https://alphacephei.com/vosk/models) 列为 Apache-2.0，归档 SHA-256：`3AF8B0E7E0F835AE9D414CE5DF580237A3CFB08D586C9FBBB0F7FF29AD5B14BA`。Windows Vosk 可能无法打开中文目录，`-SpeechModel` 用 ASCII 目录。权重不随仓库分发。
- [小智 ESP32](https://github.com/78/xiaozhi-esp32) 及 [小智服务端](https://github.com/xinnan-tech/xiaozhi-esp32-server) 只参考会话与采放分离思路；未复制源码、安装服务、接入云账号或复用其通信协议。
- 合成播报使用本机安装的 Windows 中文语音；不上传录音，不使用 Edge-TTS 服务。地图沿用 CityNexus 的 Photon/Valhalla 适配。全部对话事件仅保留在本机临时会话内。
