# DLNA视频推流器

一个基于Python+Tkinter的DLNA视频推流GUI程序，支持远程视频推流、本地视频服务器推流、播放控制和进度控制。

![](logo.png)



## 功能特性

- 🔍 **设备发现** - SSDP自动发现局域网DLNA设备
- 🌐 **远程推流** - 直接播放网络视频URL
- 📁 **本地服务器** - 内置HTTP视频服务器，支持断点续传
- 🎮 **播放控制** - 播放/暂停/停止/进度跳转
- 💾 **配置持久化** - 自动保存设备地址和播放历史

## 设备支持情况

- ✅ bilibili 云视听小电视

- ✅ 奇异果 TV

- ✅ 云视听极光

## 预览图片

![](preview.png)

## 环境要求

- Python 3.7+
- 依赖: `requests`

```bash
pip install requests
```

## 使用方式

```bash
python app.py
```

## 界面说明

| 区域 | 功能                                |
| :--- | :---------------------------------- |
| 左侧 | 设备配置、远程视频URL、本地文件选择 |
| 右侧 | 播放控制、进度条、日志输出          |

## 技术栈

- **GUI**: Tkinter + ttk
- **网络**: SSDP设备发现、HTTP Range请求
- **协议**: UPnP/DLNA AVTransport

## 配置存储

配置文件位于 `~/.dlna-player/config.json`

## 编译打包

```bash
pyinstaller --onefile --windowed --upx-dir="D:\Program Files\upx" --add-data "logo.ico;." --icon=logo.ico app.py
```

