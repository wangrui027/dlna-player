#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
DLNA视频推流GUI程序
支持：远程视频推流、本地视频服务器推流、播放控制、进度控制
"""

import http.server
import inspect
import json
import mimetypes
import os
import re
import socket
import socketserver
import sys
import threading
import time
import tkinter as tk
import urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from tkinter import ttk, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText
from urllib.parse import urljoin, urlparse, urlunparse, quote, unquote

import requests


# ==================== 工具函数 ====================
def get_timestamp():
    """获取当前时间戳，格式：YYYY-MM-DD HH:MM:SS"""
    return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime())


def get_public_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def console_log(msg, level="INFO"):
    """自定义控制台日志函数

    Args:
        msg: 日志消息
        level: 日志级别 (INFO, DEBUG, WARNING, ERROR)
    """
    # 获取调用栈信息
    frame = inspect.currentframe().f_back
    frame.f_code.co_filename.split('/')[-1]
    lineno = frame.f_lineno
    func_name = frame.f_code.co_name

    # 获取类名（如果存在）
    class_name = ""
    if 'self' in frame.f_locals:
        class_name = frame.f_locals['self'].__class__.__name__
    elif 'cls' in frame.f_locals:
        class_name = frame.f_locals['cls'].__name__

    # 当前时间
    timestamp = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime())

    # 构建日志前缀
    if class_name:
        prefix = f"[{timestamp}] [{level}] [{class_name}.{func_name}:{lineno}]"
    else:
        prefix = f"[{timestamp}] [{level}] [{func_name}:{lineno}]"

    # 打印日志
    print(f"{prefix} {msg}")


def time_to_seconds(time_str):
    """将时间字符串(HH:MM:SS 或 HH:MM:SS.000)转换为秒数"""
    try:
        # 移除毫秒部分（如果存在）
        if '.' in time_str:
            time_str = time_str.split('.')[0]

        # 处理可能的时间格式
        parts = time_str.split(':')
        if len(parts) == 3:
            h, m, s = map(int, parts)
            return h * 3600 + m * 60 + s
        elif len(parts) == 2:
            m, s = map(int, parts)
            return m * 60 + s
        else:
            return 0
    except Exception as e:
        print(f"时间转换错误: {e}, 输入: {time_str}")
        return 0


def seconds_to_time(seconds):
    """将秒数转换为时间字符串(HH:MM:SS)"""
    h = seconds // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def get_title_from_url(url):
    parsed = urlparse(url)
    clean_path = parsed.path
    filename = os.path.basename(clean_path)
    return unquote(filename)


# ==================== 配置文件管理 ====================
class ConfigManager:
    def __init__(self, config_file="config.json"):
        config_dir = os.path.join(os.path.expanduser("~"), ".dlna-player")
        # 创建目录
        os.makedirs(config_dir, exist_ok=True)
        # 设置配置文件路径
        self.config_file = os.path.join(config_dir, config_file)
        self.config = self.load_config()

    def load_config(self):
        """加载配置文件"""
        default_config = {
            "device_url": "",
            "video_url": "",
            "local_file": "",
            "server_port": 32768,
            "last_device": None,
            "discovered_devices": []
        }

        try:
            if os.path.exists(self.config_file):
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    loaded_config = json.load(f)
                    # 合并默认配置和加载的配置
                    default_config.update(loaded_config)
                    return default_config
        except Exception as e:
            print(f"加载配置文件失败: {e}")

        return default_config

    def save_config(self):
        """保存配置文件"""
        try:
            with open(self.config_file, 'w', encoding='utf-8') as f:
                json.dump(self.config, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            print(f"保存配置文件失败: {e}")
            return False

    def update_device_url(self, url):
        self.config["device_url"] = url
        self.save_config()

    def update_video_url(self, url):
        self.config["video_url"] = url
        self.save_config()

    def update_local_file(self, file_path):
        self.config["local_file"] = file_path
        self.save_config()

    def update_server_port(self, port):
        self.config["server_port"] = port
        self.save_config()

    def update_last_device(self, device_info):
        self.config["last_device"] = device_info
        self.save_config()

    def update_discovered_devices(self, devices):
        self.config["discovered_devices"] = devices
        self.save_config()


# ==================== SSDP设备发现 ====================
class SSDPDiscovery:
    """SSDP设备发现类"""

    SSDP_ADDR = "239.255.255.250"
    SSDP_PORT = 1900
    SSDP_MX = 2
    # SSDP_ST = "ssdp:all"
    SSDP_ST = "upnp:rootdevice"

    # SSDP_ST = "urn:schemas-upnp-org:device:MediaRenderer:1"

    def __init__(self, timeout=3):
        self.timeout = timeout
        self.devices = []

    def discover(self):
        """发现网络中的DLNA设备"""
        raw_devices = {}  # location -> (ip, st)
        sock = None

        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.settimeout(self.timeout)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)

            # 发送SSDP搜索请求
            search_request = (
                f'M-SEARCH * HTTP/1.1\r\n'
                f'HOST: {self.SSDP_ADDR}:{self.SSDP_PORT}\r\n'
                f'MAN: "ssdp:discover"\r\n'
                f'MX: {self.SSDP_MX}\r\n'
                f'ST: {self.SSDP_ST}\r\n'
                '\r\n'
            )

            sock.sendto(search_request.encode(), (self.SSDP_ADDR, self.SSDP_PORT))

            start = time.time()
            while time.time() - start < self.timeout:
                try:
                    data, addr = sock.recvfrom(1024)
                    # 解析响应
                    headers = {}
                    for line in data.decode().split('\r\n'):
                        if ': ' in line:
                            k, v = line.split(': ', 1)
                            headers[k.lower()] = v

                    location = headers.get('location')
                    st = headers.get('st', '')
                    if location:
                        raw_devices[location] = (addr[0], st)  # 存储ip和st

                except socket.timeout:
                    continue
        finally:
            if sock:
                sock.close()

        # 并发获取名称
        self.devices = []
        with ThreadPoolExecutor(max_workers=10) as ex:
            futures = {ex.submit(self._quick_get_name, loc): loc for loc in raw_devices}
            for f in as_completed(futures):
                loc = futures[f]
                name = f.result()
                if name:  # 只添加成功获取名称的设备
                    ip, st = raw_devices[loc]
                    self.devices.append({
                        'location': loc,
                        'name': name,
                        'address': ip,
                        'st': st
                    })

        # 按名称排序
        self.devices.sort(key=lambda x: x['name'])
        return self.devices

    def _quick_get_name(self, location):
        """快速获取设备名称"""
        try:
            r = requests.get(location, timeout=1)
            import re
            match = re.search(r'<friendlyName[^>]*>(.*?)</friendlyName>', r.text, re.DOTALL)
            return match.group(1).strip() if match else None
        except:
            return None

# ==================== DLNA客户端类 ====================
class SimpleDLNA:
    def __init__(self, device_url, status_callback=None):
        """初始化DLNA设备"""
        self.device_url = device_url
        self.control_url = None
        self.current_uri = None
        self.status_callback = status_callback
        self._get_control_url()

    def _log(self, message):
        """日志回调"""
        if self.status_callback:
            self.status_callback(message)

    def _get_control_url(self):
        """获取AVTransport服务的control URL"""
        try:
            resp = requests.get(self.device_url, timeout=5)
            root = ET.fromstring(resp.text)

            # 查找AVTransport服务的control URL
            for service in root.findall('.//{urn:schemas-upnp-org:device-1-0}service'):
                st = service.find('{urn:schemas-upnp-org:device-1-0}serviceType')
                if st is not None and 'AVTransport' in st.text:
                    control_url = service.find('{urn:schemas-upnp-org:device-1-0}controlURL')
                    if control_url is not None:
                        parsed_url = urlparse(self.device_url)
                        base_url = urlunparse((parsed_url.scheme, parsed_url.netloc, '', '', '', ''))
                        base_url_with_slash = base_url.rstrip('/') + '/'
                        self.control_url = urljoin(base_url_with_slash, control_url.text.lstrip('/'))
                        return

            self._log("❌ 未找到AVTransport服务")
            raise Exception("未找到AVTransport服务")

        except Exception as e:
            self._log(f"❌ 连接失败: {e}")
            raise

    def _encode_url(self, url):
        """
        对URL进行编码，但保留协议、域名和认证信息
        避免对已编码的URL重复编码
        """
        # 解析URL
        parsed = urlparse(url)

        # 如果没有路径，直接返回原URL
        if not parsed.path or parsed.path == '/':
            return url

        # 将路径按 '/' 分割
        path_segments = parsed.path.split('/')

        # 对每个部分：先解码，再重新编码
        encoded_segments = []
        for segment in path_segments:
            if segment:  # 忽略空字符串
                # 先解码（确保处理的是原始字符）
                decoded = unquote(segment)
                # 重新编码
                encoded = quote(decoded)
                encoded_segments.append(encoded)
            else:
                encoded_segments.append('')

        # 重新组合路径
        encoded_path = '/'.join(encoded_segments)

        # 如果没有路径以 '/' 开头，保持原样
        if parsed.path.startswith('/') and not encoded_path.startswith('/'):
            encoded_path = '/' + encoded_path

        # 重新构建URL
        encoded_url = urlunparse((
            parsed.scheme,
            parsed.netloc,
            encoded_path,
            parsed.params,
            parsed.query,
            parsed.fragment
        ))

        return encoded_url

    def _send_action(self, action, args=None):
        """发送UPnP动作"""
        if not self.control_url:
            return None

        # 构建SOAP请求
        soap_body = f'''<?xml version="1.0" encoding="utf-8"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">
  <s:Body>
    <u:{action} xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'''

        if args:
            for key, value in args.items():
                # 确保XML中的特殊字符也被转义
                if isinstance(value, str):
                    value = value.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
                soap_body += f'\n      <{key}>{value}</{key}>'

        soap_body += f'''
    </u:{action}>
  </s:Body>
</s:Envelope>'''

        headers = {
            'Content-Type': 'text/xml; charset="utf-8"',
            'SOAPACTION': f'"urn:schemas-upnp-org:service:AVTransport:1#{action}"'
        }

        try:
            resp = requests.post(self.control_url, data=soap_body.encode('utf-8'), headers=headers, timeout=10)
            if resp.status_code == 200:
                return True
            else:
                self._log(f"响应码: {resp.status_code}")
                return False
        except Exception as e:
            self._log(f"请求异常: {e}")
            return False

    def get_protocol_info(self, encoded_url):
        parsed = urlparse(encoded_url)
        filename = os.path.basename(parsed.path)
        mime_type, _ = mimetypes.guess_type(filename)
        if mime_type is None:
            mime_type = "application/octet-stream"
        return f"http-get:*:{mime_type}:*"

    def play_url(self, url):
        self._log("📺 准备播放")

        encoded_url = self._encode_url(url)
        title = get_title_from_url(url)
        protocol_info = self.get_protocol_info(title)

        didl_metadata = f'''<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"
            xmlns:dc="http://purl.org/dc/elements/1.1/"
            xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">
          <item id="0" parentID="0" restricted="1">
            <dc:title>{title}</dc:title>
            <upnp:class>object.item.videoItem</upnp:class>
            <res protocolInfo="{protocol_info}">{encoded_url}</res>
          </item>
        </DIDL-Lite>'''

        args = {
            'InstanceID': 0,
            'CurrentURI': encoded_url,
            'CurrentURIMetaData': didl_metadata
        }

        if self._send_action('SetAVTransportURI', args):
            self.current_uri = encoded_url
            time.sleep(1)
            if self._send_action('Play', {'InstanceID': 0, 'Speed': '1'}):
                return True

        self._log("❌ 播放失败")
        return False

    def play(self):
        """恢复播放"""
        if self._send_action('Play', {'InstanceID': 0, 'Speed': '1'}):
            return True
        self._log("❌ 恢复失败")
        return False

    def pause(self):
        """暂停播放"""
        if self._send_action('Pause', {'InstanceID': 0}):
            return True
        self._log("❌ 暂停失败")
        return False

    def stop(self):
        """停止播放"""
        if self._send_action('Stop', {'InstanceID': 0}):
            return True
        self._log("❌ 停止失败")
        return False

    def seek(self, position):
        """跳转到指定位置（秒），使用带毫秒的UPnP时间格式"""
        # 将秒转换为UPnP时间格式 H:MM:SS.000
        hours = position // 3600
        minutes = (position % 3600) // 60
        seconds = position % 60
        # 使用带毫秒的格式（毫秒部分设为0）
        time_str = f"{hours:02d}:{minutes:02d}:{seconds:02d}.000"

        args = {
            'InstanceID': 0,
            'Unit': 'REL_TIME',
            'Target': time_str
        }

        if self._send_action('Seek', args):
            self._log(f"⏩ 跳转到 {time_str}")
            return True
        self._log("❌ 跳转失败")
        return False

    def get_position_info(self):
        """获取当前播放位置信息"""
        if not self.control_url:
            return None

        # 构建SOAP请求
        soap_body = '''<?xml version="1.0" encoding="utf-8"?>
    <s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">
      <s:Body>
        <u:GetPositionInfo xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">
          <InstanceID>0</InstanceID>
        </u:GetPositionInfo>
      </s:Body>
    </s:Envelope>'''

        headers = {
            'Content-Type': 'text/xml; charset="utf-8"',
            'SOAPACTION': '"urn:schemas-upnp-org:service:AVTransport:1#GetPositionInfo"'
        }

        try:
            resp = requests.post(self.control_url, data=soap_body.encode('utf-8'), headers=headers, timeout=5)
            if resp.status_code == 200:
                # 解析响应获取播放位置和时长
                root = ET.fromstring(resp.text)
                ns = {'s': 'http://schemas.xmlsoap.org/soap/envelope/'}
                body = root.find('s:Body', ns)
                if body is not None:
                    # 查找响应
                    for elem in body.iter():
                        if 'GetPositionInfoResponse' in elem.tag:
                            pos_info = elem
                            break
                    else:
                        return None

                    if pos_info is not None:
                        rel_time = None
                        track_duration = None
                        for child in pos_info:
                            if 'RelTime' in child.tag:
                                rel_time = child.text  # 保持原始格式，包含毫秒
                            elif 'TrackDuration' in child.tag:
                                track_duration = child.text  # 保持原始格式，包含毫秒

                        if rel_time and track_duration:
                            return {
                                'rel_time': rel_time,  # 原始格式（可能包含毫秒）
                                'track_duration': track_duration  # 原始格式（可能包含毫秒）
                            }
                return None
        except Exception as e:
            print(f"获取位置信息异常: {e}")
            return None


# ==================== 视频服务器类 ====================
# Windows 上所有需要静默的网络错误
_SILENT_ERRORS = (
    ConnectionResetError,  # 10054
    ConnectionAbortedError,  # 10053
    BrokenPipeError,  # 32
    OSError,  # 兜底
)


class RangeRequestHandler(http.server.SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def __init__(self, *args, **kwargs):
        self.file_path = kwargs.pop("file_path", None)
        self.log_callback = kwargs.pop("log_callback", None)
        super().__init__(*args, **kwargs)

    def handle(self):
        try:
            super().handle()
        except _SILENT_ERRORS:
            pass

    def log_message(self, format, *args):
        # 只记录关键信息，忽略普通请求日志
        if self.log_callback:
            # 解析请求信息
            message = format % args
            # 只记录错误或重要信息，忽略 206 和 200 的请求日志
            if any(keyword in message for keyword in ['Error', 'error', '无法', '失败']):
                self.log_callback(f"⚠️ {message}")

    def guess_type(self, path):
        mime, _ = mimetypes.guess_type(path)
        if mime is None:
            ext = os.path.splitext(path)[1].lower()
            video_mimes = {
                '.mp4': 'video/mp4',
                '.mkv': 'video/x-matroska',
                '.avi': 'video/x-msvideo',
                '.mov': 'video/quicktime',
                '.webm': 'video/webm',
                '.flv': 'video/x-flv',
                '.ts': 'video/mp2t',
                '.m3u8': 'application/vnd.apple.mpegurl',
            }
            mime = video_mimes.get(ext, 'application/octet-stream')
        return mime

    def do_HEAD(self):
        file_path = self.file_path
        if not os.path.exists(file_path):
            self.send_error(404, "File not found")
            return

        file_size = os.path.getsize(file_path)
        mime_type = self.guess_type(file_path)

        self.send_response(200)
        self.send_header("Content-Type", mime_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(file_size))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

    def do_GET(self):
        file_path = self.file_path

        if not os.path.exists(file_path):
            self.send_error(404, "File not found")
            return

        file_size = os.path.getsize(file_path)
        mime_type = self.guess_type(file_path)
        filename = os.path.basename(file_path)
        filename_encoded = urllib.parse.quote(filename)

        range_header = self.headers.get("Range")
        start, end = 0, file_size - 1

        if range_header:
            match = re.match(r"bytes=(\d+)-(\d*)", range_header)
            if match:
                start = int(match.group(1))
                end_str = match.group(2)
                if end_str:
                    end = min(int(end_str), file_size - 1)
                start = min(start, file_size - 1)
            else:
                self.send_error(400, "Invalid Range header")
                return

        content_length = end - start + 1
        is_partial = range_header is not None

        if is_partial:
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        else:
            self.send_response(200)

        self.send_header("Content-Type", mime_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(content_length))
        self.send_header("Content-Disposition", f'inline; filename="{filename_encoded}"')
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "public, max-age=3600")
        self.end_headers()

        if self.command == 'HEAD':
            return

        try:
            with open(file_path, "rb") as f:
                f.seek(start)
                remaining = content_length
                buf_size = 1024 * 256

                while remaining > 0:
                    to_read = min(buf_size, remaining)
                    chunk = f.read(to_read)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except _SILENT_ERRORS:
            pass


class ThreadedTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def handle_error(self, request, client_address):
        exc_type, _, _ = sys.exc_info()
        if issubclass(exc_type, _SILENT_ERRORS):
            return
        print(f"[错误] {client_address}: {exc_type.__name__}")


class VideoServer:
    def __init__(self, log_callback=None):
        self.log_callback = log_callback
        self.server = None
        self.server_thread = None
        self.running = False
        self.file_path = None
        self.port = 32768
        self.public_ip = get_public_ip()
        self.filename = None

    def _log(self, message):
        if self.log_callback:
            self.log_callback(message)

    def start(self, file_path, port=32768):
        if self.running:
            self._log("服务器已在运行中")
            return False

        self.file_path = os.path.abspath(file_path)
        self.filename = os.path.basename(self.file_path)
        self.port = port

        if not os.path.exists(self.file_path):
            self._log(f"错误: 文件不存在 - {self.file_path}")
            return False

        self._log("=" * 50)
        self._log("启动视频文件服务器")
        self._log("=" * 50)
        self._log(f"文件: {self.filename}")
        self._log(f"大小: {os.path.getsize(self.file_path) / (1024 * 1024):.2f} MB")
        self._log("-" * 50)
        self._log(f"局域网地址: http://{self.public_ip}:{self.port}/{self.filename}")
        self._log("-" * 50)

        def handler(*args, **kwargs):
            return RangeRequestHandler(*args, file_path=self.file_path, log_callback=self._log, **kwargs)

        try:
            self.server = ThreadedTCPServer(("", self.port), handler)
            self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
            self.server_thread.start()
            self.running = True
            self._log("✅ 服务器已启动")
            self._log("=" * 50)
            return True
        except Exception as e:
            self._log(f"❌ 服务器启动失败: {e}")
            return False

    def stop(self):
        if self.server and self.running:
            self._log("正在停止服务器...")
            self.server.shutdown()
            self.server.server_close()
            self.running = False
            self._log("✅ 服务器已停止")

    def get_stream_url(self):
        if self.running and self.filename:
            return f"http://{self.public_ip}:{self.port}/{self.filename}"
        return None


# ==================== GUI主程序 ====================
class DLNAGui:
    def __init__(self, root):
        self.root = root
        self.root.title("DLNA视频推流器")
        self.root.geometry("950x720")
        self.root.minsize(850, 650)

        self.set_window_icon()

        # 设置样式
        self.style = ttk.Style()
        self.style.theme_use('clam')
        self.style.configure('TEntry', padding=(5, 5))
        self.style.configure('TSpinbox', padding=(5, 4))

        # 配置颜色
        self.bg_color = '#f5f5f5'
        self.primary_color = '#2196F3'
        self.success_color = '#4CAF50'
        self.warning_color = '#FF9800'
        self.error_color = '#F44336'

        self.root.configure(bg=self.bg_color)

        # 初始化配置管理器
        self.config_manager = ConfigManager()

        # 变量
        self.device_url = tk.StringVar(value=self.config_manager.config["device_url"])
        self.video_url = tk.StringVar(value=self.config_manager.config["video_url"])
        self.local_file = tk.StringVar(value=self.config_manager.config["local_file"])
        self.server_port = tk.IntVar(value=self.config_manager.config["server_port"])
        self.current_position = tk.StringVar(value="00:00:00")
        self.total_duration = tk.StringVar(value="00:00:00")
        self.progress_value = tk.DoubleVar(value=0)
        self.current_mode = None
        self.discovered_devices = []  # 存储发现的设备列表
        self.selected_device = tk.StringVar()  # 选中的设备

        # 状态变量
        self.dlna = None
        self.video_server = None
        self.is_playing = False
        self.is_paused = False
        self.update_thread_running = False
        self.current_stream_url = None
        self.last_position_time = 0
        self.last_position_seconds = 0
        self.total_seconds = 0

        # 拖动标记
        self.user_dragging = False

        # seek 状态跟踪
        self.is_seeking = False
        self.seek_target = 0
        self.seek_start_time = 0
        self.seek_timeout = 5
        self.seek_convergence_threshold = 10
        self.min_seek_delay = 0.3

        # 创建界面
        self.create_widgets()

        # 绑定关闭事件
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

        # 启动进度更新线程
        self.start_progress_update()

        # 程序启动后自动发现设备和连接设备
        self.root.after(100, self.auto_discover_devices)
        if self.device_url.get():
            self.root.after(500, self.auto_connect_device)

    def set_window_icon(self):
        """设置窗口标题栏图标"""
        try:
            # 统一的资源路径获取函数
            def resource_path(relative_path):
                """获取资源的绝对路径，兼容开发环境和PyInstaller打包环境"""
                try:
                    # PyInstaller 创建的临时文件夹
                    base_path = sys._MEIPASS
                except Exception:
                    # 开发环境，使用脚本所在目录
                    base_path = os.path.dirname(os.path.abspath(__file__))
                return os.path.join(base_path, relative_path)
            icon_path = resource_path("logo.ico")
            if os.path.exists(icon_path):
                self.root.iconbitmap(icon_path)
        except Exception as e:
            print(f"设置图标失败: {e}")

    def create_widgets(self):
        # 主框架
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)

        # 标题
        title_label = ttk.Label(main_frame, text="DLNA视频推流器",
                                font=('Microsoft YaHei', 18, 'bold'),
                                foreground=self.primary_color)
        title_label.pack(pady=(0, 15))

        # 创建左右分栏
        paned = ttk.PanedWindow(main_frame, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True)

        # 左侧面板 - 设备配置和视频源
        left_frame = ttk.Frame(paned, padding="10")
        paned.add(left_frame, weight=1)

        # ========== 设备配置分组 ==========
        device_group = ttk.LabelFrame(left_frame, text="📡 DLNA设备", padding="10")
        device_group.pack(fill=tk.X, pady=(0, 10))

        # 设备发现区域
        discover_frame = ttk.Frame(device_group)
        discover_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(discover_frame, text="发现设备:").pack(anchor=tk.W, pady=(0, 5))

        device_selector_frame = ttk.Frame(discover_frame)
        device_selector_frame.pack(fill=tk.X)

        # 设备下拉框
        style = ttk.Style()
        style.configure("Custom.TCombobox", padding=(4, 4))  # 左右、上下内边距
        self.device_combo = ttk.Combobox(
            device_selector_frame,
            textvariable=self.selected_device,
            state='readonly',
            style="Custom.TCombobox"
        )
        self.device_combo.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.device_combo.bind('<<ComboboxSelected>>', self.on_device_selected)

        # 刷新设备按钮
        ttk.Button(device_selector_frame, text="🔄 刷新",
                   command=self.discover_devices,
                   width=8, padding=(5, 3)).pack(side=tk.RIGHT, padx=(5, 0))

        ttk.Separator(device_group, orient='horizontal').pack(fill=tk.X, pady=10)

        # 手动输入区域
        ttk.Label(device_group, text="或手动输入设备描述文件URL:").pack(anchor=tk.W, pady=(0, 5))
        device_entry = ttk.Entry(device_group, textvariable=self.device_url, font=('Consolas', 10))
        device_entry.pack(fill=tk.X, pady=(0, 10))

        btn_frame = ttk.Frame(device_group)
        btn_frame.pack(fill=tk.X)

        ttk.Button(btn_frame, text="连接设备", command=self.connect_device,
                   style='Primary.TButton').pack(side=tk.LEFT, padx=(0, 5))

        ttk.Button(btn_frame, text="保存到配置",
                   command=self.save_current_device).pack(side=tk.LEFT)

        # ========== 场景一：远程视频 ==========
        remote_group = ttk.LabelFrame(left_frame, text="🌐 远程视频推流", padding="10")
        remote_group.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(remote_group, text="视频文件URL:").pack(anchor=tk.W, pady=(0, 5))
        remote_entry = ttk.Entry(remote_group, textvariable=self.video_url, font=('Consolas', 10))
        remote_entry.pack(fill=tk.X, pady=(0, 10))
        remote_entry.bind('<FocusOut>', lambda e: self.config_manager.update_video_url(self.video_url.get()))

        ttk.Button(remote_group, text="播放远程视频",
                   command=self.play_remote_video,
                   style='Success.TButton').pack(anchor=tk.W)

        # ========== 场景二：本地视频服务器 ==========
        local_group = ttk.LabelFrame(left_frame, text="📁 本地视频推流", padding="10")
        local_group.pack(fill=tk.X, pady=(0, 10))

        file_frame = ttk.Frame(local_group)
        file_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(file_frame, text="选择视频文件:").pack(anchor=tk.W, pady=(0, 5))

        file_entry_frame = ttk.Frame(file_frame)
        file_entry_frame.pack(fill=tk.X)

        self.file_entry = ttk.Entry(file_entry_frame, textvariable=self.local_file, font=('Consolas', 10))
        self.file_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.file_entry.bind('<FocusOut>', lambda e: self.config_manager.update_local_file(self.local_file.get()))

        ttk.Button(file_entry_frame, text="浏览", command=self.browse_file,
                   width=8, padding=(10, 3)).pack(side=tk.RIGHT, padx=(5, 0))

        port_frame = ttk.Frame(local_group)
        port_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(port_frame, text="端口:").pack(side=tk.LEFT)
        port_spinbox = ttk.Spinbox(port_frame, from_=1024, to=65535,
                                   textvariable=self.server_port, width=10)
        port_spinbox.pack(side=tk.LEFT, padx=(5, 0))
        port_spinbox.bind('<FocusOut>', lambda e: self.config_manager.update_server_port(self.server_port.get()))

        ttk.Button(local_group, text="启动并推流",
                   command=self.start_local_server,
                   style='Success.TButton').pack(anchor=tk.W)

        # ========== 右侧面板 - 播放控制 ==========
        right_frame = ttk.Frame(paned, padding="10")
        paned.add(right_frame, weight=1)

        # 播放控制分组
        control_group = ttk.LabelFrame(right_frame, text="🎮 播放控制", padding="10")
        control_group.pack(fill=tk.X, pady=(0, 10))

        # 当前播放信息
        info_frame = ttk.Frame(control_group)
        info_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(info_frame, text="当前播放:").pack(anchor=tk.W)
        self.current_info_label = ttk.Label(info_frame, text="未播放",
                                            font=('Microsoft YaHei', 9))
        self.current_info_label.pack(anchor=tk.W, pady=(2, 0))

        # 进度条
        progress_frame = ttk.Frame(control_group)
        progress_frame.pack(fill=tk.X, pady=(10, 5))

        self.progress_bar = ttk.Scale(progress_frame, from_=0, to=100,
                                      variable=self.progress_value,
                                      orient=tk.HORIZONTAL,
                                      command=self.on_progress_change)
        self.progress_bar.pack(fill=tk.X)

        # 绑定鼠标按下/松开事件
        self.progress_bar.bind("<ButtonPress-1>", self.on_progress_press)
        self.progress_bar.bind("<ButtonRelease-1>", self.on_progress_release)

        # 时间显示
        time_frame = ttk.Frame(control_group)
        time_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(time_frame, textvariable=self.current_position,
                  font=('Consolas', 10)).pack(side=tk.LEFT)
        ttk.Label(time_frame, text="/").pack(side=tk.LEFT, padx=5)
        ttk.Label(time_frame, textvariable=self.total_duration,
                  font=('Consolas', 10)).pack(side=tk.LEFT)

        # 控制按钮
        button_frame = ttk.Frame(control_group)
        button_frame.pack(fill=tk.X, pady=10)

        self.play_pause_btn = ttk.Button(button_frame, text="▶ 播放",
                                         command=self.toggle_play_pause,
                                         style='Primary.TButton')
        self.play_pause_btn.pack(side=tk.LEFT, padx=2, fill=tk.X, expand=True)

        self.stop_btn = ttk.Button(button_frame, text="⏹ 停止",
                                   command=self.stop,
                                   style='Error.TButton')
        self.stop_btn.pack(side=tk.LEFT, padx=2, fill=tk.X, expand=True)

        # 日志显示
        log_group = ttk.LabelFrame(right_frame, text="📋 运行日志", padding="10")
        log_group.pack(fill=tk.BOTH, expand=True)

        log_frame = ttk.Frame(log_group)
        log_frame.pack(fill=tk.BOTH, expand=True)

        self.log_text = ScrolledText(log_frame, height=15, width=40,
                                     font=('Consolas', 9),
                                     bg='white',
                                     state='disabled')
        self.log_text.pack(fill=tk.BOTH, expand=True)

        # 配置标签样式
        self.log_text.tag_config('info', foreground='black')
        self.log_text.tag_config('success', foreground='green')
        self.log_text.tag_config('error', foreground='red')
        self.log_text.tag_config('warning', foreground='orange')

        # 清空日志按钮
        clear_log_btn = ttk.Button(log_group, text="清空日志",
                                   command=self.clear_log)
        clear_log_btn.pack(anchor=tk.E, pady=(5, 0))

        # 底部状态栏
        status_frame = ttk.Frame(main_frame)
        status_frame.pack(fill=tk.X, pady=(10, 0))

        self.status_label = ttk.Label(status_frame, text="就绪",
                                      font=('Microsoft YaHei', 9))
        self.status_label.pack(side=tk.LEFT)

        # 设置按钮样式
        self.style.configure('Primary.TButton', background=self.primary_color)
        self.style.configure('Success.TButton', background=self.success_color)
        self.style.configure('Warning.TButton', background=self.warning_color)
        self.style.configure('Error.TButton', background=self.error_color)

        # 初始状态：所有按钮禁用
        self.update_button_states()

    # ==================== 设备发现 ====================
    def auto_discover_devices(self):
        """自动发现设备"""
        self.log("🔄 正在自动发现DLNA设备...")
        threading.Thread(target=self.discover_devices, daemon=True).start()

    def discover_devices(self):
        """发现网络中的DLNA设备"""
        try:
            discovery = SSDPDiscovery(timeout=3)
            devices = discovery.discover()

            self.discovered_devices = devices

            # 保存到配置文件
            self.config_manager.update_discovered_devices(devices)

            # 更新下拉框
            self.root.after(0, self.update_device_combo)

            if devices:
                self.log(f"✅ 发现 {len(devices)} 个DLNA设备")
            else:
                self.log("ℹ️ 未发现DLNA设备，请手动输入")

        except Exception as e:
            self.log(f"❌ 设备发现失败: {e}", 'error')

    def update_device_combo(self):
        """更新设备下拉框"""
        if self.discovered_devices:
            display_names = []
            for device in self.discovered_devices:
                name = device.get('name', '未知设备')
                ip = device.get('address', '')
                display_names.append(f"{name} ({ip})")

            self.device_combo['values'] = display_names

            # 如果之前保存过最后使用的设备，尝试选中
            last_device = self.config_manager.config.get('last_device')
            if last_device and last_device in display_names:
                self.selected_device.set(last_device)
                self.on_device_selected()
            elif display_names:
                self.device_combo.current(0)
                self.on_device_selected()

    def on_device_selected(self, event=None):
        """设备选择事件"""
        selection = self.selected_device.get()
        if selection and self.discovered_devices:
            # 从显示名称中提取IP或找到对应的设备
            for device in self.discovered_devices:
                device_name = device.get('name', '未知设备')
                ip = device.get('address', '')
                display_name = f"{device_name} ({ip})"
                if display_name == selection:
                    self.device_url.set(device['location'])
                    self.config_manager.update_last_device(display_name)
                    self.log(f"已选择设备: {device_name} ({ip})")
                    # 自动连接设备
                    self.connect_device()
                    break

    def save_current_device(self):
        """保存当前设备URL到配置"""
        url = self.device_url.get().strip()
        if url:
            self.config_manager.update_device_url(url)
            self.log("✅ 设备URL已保存到配置")

    # ==================== 拖动事件 ====================
    def on_progress_press(self, event):
        """用户开始拖动进度条"""
        self.user_dragging = True

    def on_progress_release(self, event):
        """用户松开进度条，执行真正的 seek"""
        self.user_dragging = False

        if self.total_seconds > 0:
            target_seconds = int(self.progress_value.get() / 100 * self.total_seconds)
            self.current_position.set(seconds_to_time(target_seconds))
            self.seek_to_seconds(target_seconds)

    def on_progress_change(self, value):
        """拖动过程中只更新 UI，不发送 seek"""
        if self.user_dragging and self.total_seconds > 0:
            seconds = int(float(value) / 100 * self.total_seconds)
            self.current_position.set(seconds_to_time(seconds))

    # ==================== seek 逻辑 ====================
    def seek_to_seconds(self, seconds):
        """真正执行 seek 的函数，带状态跟踪"""
        if not self.dlna:
            return

        self.is_seeking = True
        self.seek_target = seconds
        self.seek_start_time = time.time()
        self.dlna.seek(seconds)

    # ==================== 进度更新线程 ====================
    def start_progress_update(self):
        if self.update_thread_running:
            return

        self.update_thread_running = True

        def update_loop():
            while self.update_thread_running:
                time.sleep(1)
                if not self.dlna or not self.is_playing:
                    continue

                if self.user_dragging:
                    continue

                if self.is_seeking:
                    elapsed = time.time() - self.seek_start_time

                    if elapsed < self.min_seek_delay:
                        continue

                    info = self.dlna.get_position_info()
                    if info:
                        rel = info["rel_time"]
                        current_sec = time_to_seconds(rel)

                        if abs(current_sec - self.seek_target) <= self.seek_convergence_threshold:
                            self.is_seeking = False
                        elif elapsed > self.seek_timeout:
                            self.is_seeking = False
                            self.log(f"⚠️ Seek 超时，使用设备实际位置", 'warning')
                        else:
                            continue
                    else:
                        if elapsed > self.seek_timeout:
                            self.is_seeking = False
                            self.log(f"⚠️ Seek 超时（查询失败）", 'warning')
                        continue

                # 在进度更新线程中，修改显示部分
                info = self.dlna.get_position_info()
                if info:
                    rel = info["rel_time"]  # 原始格式（可能包含毫秒）
                    dur = info["track_duration"]  # 原始格式（可能包含毫秒）

                    # 显示时去掉毫秒
                    display_rel = rel.split('.')[0] if '.' in rel else rel
                    display_dur = dur.split('.')[0] if '.' in dur else dur

                    cur_sec = time_to_seconds(rel)  # 内部计算仍使用完整的原始字符串
                    total_sec = time_to_seconds(dur)

                    self.total_seconds = total_sec

                    # 更新UI显示（去掉毫秒）
                    self.root.after(0, lambda r=display_rel: self.current_position.set(r))
                    self.root.after(0, lambda d=display_dur: self.total_duration.set(d))

                    if total_sec > 0:
                        percent = cur_sec / total_sec * 100
                        self.root.after(0, lambda p=percent: self.progress_value.set(p))

        threading.Thread(target=update_loop, daemon=True).start()

    # ==================== 播放控制 ====================
    def toggle_play_pause(self):
        if not self.dlna:
            return

        if self.is_playing and not self.is_paused:
            if self.dlna.pause():
                self.is_paused = True
                self.update_button_states()
                self.log("⏸️ 视频已暂停")
        else:
            if self.dlna.play():
                self.is_playing = True
                self.is_paused = False
                self.update_button_states()
                self.log("▶️ 视频已恢复播放")

    def stop(self):
        if self.dlna and self.dlna.stop():
            self.is_playing = False
            self.is_paused = False
            self.current_mode = None
            self.update_button_states()
            self.log("⏹️ 视频已停止")

    # ==================== 远程视频播放 ====================
    def play_remote_video(self):
        """播放远程视频"""
        url = self.video_url.get().strip()
        if not url:
            messagebox.showerror("错误", "请输入视频URL")
            return

        # 保存到配置
        self.config_manager.update_video_url(url)

        # 如果本地服务器正在运行，先停止它
        if self.video_server and self.video_server.running:
            self.log("检测到本地服务器正在运行，正在停止...")
            try:
                self.video_server.stop()
            except Exception as e:
                self.log(f"停止本地服务器时出错: {e}", 'error')

        if self.dlna and self.dlna.play_url(url):
            self.current_info_label.config(text=get_title_from_url(url))
            self.is_playing = True
            self.is_paused = False
            self.current_mode = 'remote'
            self.update_button_states()
            self.log(f"▶️ 开始播放远程视频: {url}")

    # ==================== 本地服务器 ====================
    def browse_file(self):
        path = filedialog.askopenfilename(
            filetypes=[("视频文件", "*.mp4 *.mkv *.avi *.mov *.ts *.flv *.webm"), ("所有文件", "*.*")]
        )
        if path:
            self.local_file.set(path)
            self.config_manager.update_local_file(path)

    def start_local_server(self):
        """启动本地视频服务器并推流到DLNA设备"""
        if not self.local_file.get():
            messagebox.showerror("错误", "请选择视频文件")
            return

        # 保存端口到配置
        self.config_manager.update_server_port(self.server_port.get())

        # 如果还没有服务器实例，先创建
        if not self.video_server:
            self.video_server = VideoServer(self.log)
        else:
            # 如果服务器已经在运行，先停掉
            if self.video_server.running:
                self.log("正在停止现有视频服务器...", 'warning')
                self.video_server.stop()

        # 启动新一轮服务器
        self.log(f"正在启动视频服务器，端口: {self.server_port.get()}")
        if self.video_server.start(self.local_file.get(), self.server_port.get()):
            url = self.video_server.get_stream_url()
            if url and self.dlna:
                if self.dlna.play_url(url):
                    self.current_info_label.config(text=get_title_from_url(url))
                    self.is_playing = True
                    self.is_paused = False
                    self.current_mode = 'local'
                    self.update_button_states()
                    self.log(f"✅ 本地服务器启动成功，开始推流: {url}")
                else:
                    self.log("❌ DLNA播放失败", 'error')
            else:
                self.log("❌ 无法获取流媒体URL或DLNA设备未连接", 'error')
        else:
            self.log("❌ 视频服务器启动失败", 'error')

    # ==================== 设备连接 ====================
    def connect_device(self, auto_connect=False):
        if not self.device_url.get():
            if not auto_connect:
                messagebox.showerror("错误", "请输入设备描述文件URL")
            return

        def connect():
            try:
                self.update_status("正在连接设备...")
                self.dlna = SimpleDLNA(self.device_url.get(), self.log)
                self.root.after(0, lambda: self.update_status("设备已连接"))
                self.root.after(0, lambda: self.log("✅ DLNA设备连接成功"))
                self.root.after(0, self.update_button_states)

            except Exception as e:
                self.root.after(0, lambda: self.update_status("设备连接失败"))
                self.root.after(0, lambda: self.log(f"❌ DLNA设备连接失败: {e}", 'error'))
                self.root.after(0, self.update_button_states)

        threading.Thread(target=connect, daemon=True).start()

    def auto_connect_device(self):
        self.log("🔄 正在自动连接设备...")
        self.connect_device(auto_connect=True)

    # ==================== 日志 ====================
    def log(self, message, tag='info'):
        """带时间戳的日志输出"""

        def _log():
            timestamp = get_timestamp()
            formatted_message = f"[{timestamp}] {message}"

            self.log_text.config(state='normal')
            self.log_text.insert(tk.END, formatted_message + '\n', tag)
            self.log_text.see(tk.END)
            self.log_text.config(state='disabled')

        self.root.after(0, _log)

    def clear_log(self):
        self.log_text.config(state='normal')
        self.log_text.delete(1.0, tk.END)
        self.log_text.config(state='disabled')

    # ==================== 状态更新 ====================
    def update_status(self, message):
        self.status_label.config(text=message)

    def update_button_states(self):
        connected = self.dlna is not None

        if connected:
            self.play_pause_btn.config(state=tk.NORMAL)
            self.stop_btn.config(state=tk.NORMAL)
            self.progress_bar.config(state=tk.NORMAL)

            if self.is_playing and not self.is_paused:
                self.play_pause_btn.config(text="⏸ 暂停", style='Warning.TButton')
            else:
                self.play_pause_btn.config(text="▶ 播放", style='Primary.TButton')
        else:
            self.play_pause_btn.config(state=tk.DISABLED)
            self.stop_btn.config(state=tk.DISABLED)
            self.progress_bar.config(state=tk.DISABLED)

    # ==================== 关闭窗口 ====================
    def on_closing(self):
        """关闭窗口时的处理"""
        self.log("正在关闭程序...")

        # 保存最后的配置
        self.config_manager.update_device_url(self.device_url.get())
        self.config_manager.update_video_url(self.video_url.get())
        self.config_manager.update_local_file(self.local_file.get())
        self.config_manager.update_server_port(self.server_port.get())

        # 只有当前是本地模式时才停止视频播放
        if self.current_mode == 'local' and self.dlna:
            try:
                self.log("检测到本地模式，正在停止视频播放...")
                self.dlna.stop()
            except Exception as e:
                self.log(f"停止播放时忽略错误: {e}", 'warning')
        elif self.current_mode == 'remote':
            self.log("远程模式，保持电视继续播放")
        else:
            self.log("当前无播放，直接关闭")

        # 停止本地视频服务器（如果存在且正在运行）
        if self.video_server and self.video_server.running:
            try:
                self.log("正在停止视频服务器...")
                self.video_server.stop()
            except Exception as e:
                self.log(f"停止服务器时忽略错误: {e}", 'warning')

        # 停止进度更新线程
        self.update_thread_running = False

        # 关闭窗口
        self.log("程序已关闭")
        self.root.destroy()


# ==================== 程序入口 ====================
if __name__ == "__main__":
    root = tk.Tk()
    app = DLNAGui(root)
    root.mainloop()
