# 登录验证的语音素材

数字发音取自 [Free Spoken Digit Dataset](https://github.com/Jakobovski/free-spoken-digit-dataset/tree/26eb9aaf76e81b692f806f9140c2d2777410d7a1)，作者 Jakobovski 和贡献者，发音人 Jackson，原文件为 `recordings/{0..9}_jackson_0.wav`。`digits.json` 将十个原文件的单声道 8kHz PCM 帧编码为 Base64，登录时按挑战顺序拼接并在各数字之间留短暂停顿。该音频素材与拼接音频依 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) 提供。
