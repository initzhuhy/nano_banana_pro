#!/usr/bin/env python3
"""
Nano Banana Pro - Gradio Web Interface
Nano Banana Pro - AI 文生图和图生图 Web 界面
"""

import gradio as gr
import requests
import os
import base64
from datetime import datetime, date
from PIL import Image
import io
from pathlib import Path
import logging
from dotenv import load_dotenv
import json
import ipaddress
import threading
import random
import string

# 加载环境变量
load_dotenv()

# 基础日志配置
logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s] %(levelname)s: %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger('NanoBananaPro')


class PromptRateLimiter:
    """基于提示词的重复请求限制管理器"""

    def __init__(self, max_repeat=5, storage_file="prompt_request_log.json"):
        self.max_repeat = max_repeat
        self.storage_file = Path(storage_file)
        self.lock = threading.Lock()
        self.request_data = self._load_data()
        logger.info(f"提示词限制器初始化: 重复限制 {max_repeat} 次, 存储文件: {storage_file}")

    def _load_data(self):
        """加载存储的请求数据"""
        if self.storage_file.exists():
            try:
                with open(self.storage_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    # 清理过期数据（保留最近1天）
                    return data
            except Exception as e:
                logger.error(f"加载提示词请求数据失败: {e}")
        return {'prompts': {}}

    def _save_data(self):
        """保存请求数据到文件"""
        try:
            with open(self.storage_file, 'w', encoding='utf-8') as f:
                json.dump(self.request_data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"保存提示词请求数据失败: {e}")

    def check_prompt(self, request, prompt):
        """检查提示词是否重复

        Returns:
            tuple: (allowed: bool, message: str, count: int)
        """
        if not prompt or not prompt.strip():
            return True, "", 0

        ip = self._get_ip(request)
        prompt_key = prompt.strip().lower()  # 标准化提示词

        with self.lock:
            # 初始化IP的提示词记录
            if ip not in self.request_data['prompts']:
                self.request_data['prompts'][ip] = {}

            # 检查提示词计数
            current_count = self.request_data['prompts'][ip].get(prompt_key, 0)

            if current_count >= self.max_repeat:
                logger.warning(f"IP {ip} 提示词重复次数已达上限 ({current_count}/{self.max_repeat}): {prompt_key[:50]}...")
                return False, f"⚠️  提示词重复次数过多（{current_count}次），请修改提示词后重试", current_count

            # 记录提示词
            self.request_data['prompts'][ip][prompt_key] = current_count + 1
            self._save_data()

            logger.info(f"IP {ip} 提示词计数: {prompt_key[:50]}... ({current_count + 1}/{self.max_repeat})")

            return True, "", current_count + 1

    def _get_ip(self, request):
        """从请求中获取IP地址（简化版）"""
        if request is None:
            return "unknown"

        headers = getattr(request, 'headers', {}) or {}
        for header in ['x-forwarded-for', 'x-real-ip', 'cf-connecting-ip']:
            ip_value = headers.get(header)
            if ip_value:
                if ',' in ip_value:
                    return ip_value.split(',')[0].strip()
                return ip_value

        client = getattr(request, 'client', None)
        if client:
            client_host = getattr(client, 'host', None)
            if client_host:
                return client_host

        return "unknown"

    def cleanup_old_data(self, max_age_days=7):
        """清理过旧数据"""
        # 这里可以实现定期清理逻辑
        pass


class IPRateLimiter:
    """基于公网IP的请求限制管理器"""

    def __init__(self, daily_limit=10, storage_file="ip_request_log.json"):
        self.daily_limit = daily_limit
        self.storage_file = Path(storage_file)
        self.lock = threading.Lock()
        self.request_data = self._load_data()
        logger.info(f"IP限制器初始化: 每日限制 {daily_limit} 次, 存储文件: {storage_file}")

    def _load_data(self):
        """加载存储的请求数据"""
        if self.storage_file.exists():
            try:
                with open(self.storage_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    # 清理过期数据（非今天的数据）
                    today = str(date.today())
                    if data.get('date') != today:
                        logger.info(f"清理过期数据，旧日期: {data.get('date')}, 今日: {today}")
                        return {'date': today, 'ips': {}}
                    return data
            except Exception as e:
                logger.error(f"加载IP请求数据失败: {e}")
        return {'date': str(date.today()), 'ips': {}}

    def _save_data(self):
        """保存请求数据到文件"""
        try:
            with open(self.storage_file, 'w', encoding='utf-8') as f:
                json.dump(self.request_data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"保存IP请求数据失败: {e}")

    def is_private_ip(self, ip_str):
        """判断是否为私有/局域网IP"""
        try:
            ip = ipaddress.ip_address(ip_str)
            # 检查是否为私有IP、环回地址、链路本地地址
            return (
                ip.is_private or
                ip.is_loopback or
                ip.is_link_local or
                ip.is_reserved or
                ip.is_multicast
            )
        except ValueError:
            return True  # 无效IP视为私有IP

    def get_real_ip(self, request):
        """从请求中获取真实的公网IP"""
        if request is None:
            logger.warning("请求对象为空，无法获取IP")
            return None

        # 尝试获取真实IP的顺序
        ip_headers = [
            'x-forwarded-for',
            'x-real-ip',
            'cf-connecting-ip',  # Cloudflare
            'true-client-ip',    # Akamai
            'x-client-ip',
        ]

        headers = getattr(request, 'headers', {}) or {}

        # 调试日志：打印所有相关头部
        for key in headers:
            if 'ip' in key.lower() or 'forward' in key.lower() or 'client' in key.lower():
                logger.debug(f"IP相关头部 - {key}: {headers.get(key)}")

        # 尝试从各种头部获取IP
        for header in ip_headers:
            ip_value = headers.get(header)
            if ip_value:
                # X-Forwarded-For 可能包含多个IP，取第一个（最原始的客户端IP）
                if ',' in ip_value:
                    ips = [ip.strip() for ip in ip_value.split(',')]
                    for ip in ips:
                        if not self.is_private_ip(ip):
                            logger.info(f"从 {header} 获取公网IP: {ip}")
                            return ip
                elif not self.is_private_ip(ip_value):
                    logger.info(f"从 {header} 获取公网IP: {ip_value}")
                    return ip_value

        # 尝试从 client.host 获取
        client = getattr(request, 'client', None)
        if client:
            client_host = getattr(client, 'host', None)
            if client_host and not self.is_private_ip(client_host):
                logger.info(f"从 client.host 获取公网IP: {client_host}")
                return client_host

        # 如果都获取不到公网IP，记录警告
        logger.warning("无法获取公网IP，可能是局域网访问或代理配置问题")
        return None

    def check_and_record(self, request):
        """检查IP是否超过限制，如果没有则记录请求

        Returns:
            tuple: (allowed: bool, message: str, remaining: int)
        """
        ip = self.get_real_ip(request)

        if ip is None:
            # 无法获取公网IP时，降级处理：允许请求但记录警告
            logger.warning("无法获取公网IP，降级为允许请求")
            return True, "无法获取公网IP，降级处理", self.daily_limit

        with self.lock:
            today = str(date.today())

            # 检查日期是否变更，变更则重置数据
            if self.request_data.get('date') != today:
                logger.info(f"日期变更，重置IP请求计数: {self.request_data.get('date')} -> {today}")
                self.request_data = {'date': today, 'ips': {}}

            # 获取当前IP的请求次数
            current_count = self.request_data['ips'].get(ip, 0)
            remaining = self.daily_limit - current_count

            if current_count >= self.daily_limit:
                logger.warning(f"IP {ip} 已达到每日限制 ({current_count}/{self.daily_limit})")
                return False, f"您的IP ({ip}) 今日请求次数已达上限 ({self.daily_limit}次)", 0

            # 记录请求
            self.request_data['ips'][ip] = current_count + 1
            self._save_data()

            remaining = self.daily_limit - current_count - 1
            logger.info(f"IP {ip} 请求记录: {current_count + 1}/{self.daily_limit}, 剩余: {remaining}")

            return True, f"IP: {ip}", remaining

    def get_stats(self):
        """获取当前统计信息"""
        with self.lock:
            return {
                'date': self.request_data.get('date'),
                'total_ips': len(self.request_data.get('ips', {})),
                'total_requests': sum(self.request_data.get('ips', {}).values())
            }

    def get_remaining(self, request):
        """获取指定IP的剩余请求次数（不消耗次数）

        Returns:
            tuple: (ip: str, used: int, remaining: int, limit: int)
        """
        ip = self.get_real_ip(request)

        if ip is None:
            return "未知", 0, self.daily_limit, self.daily_limit

        with self.lock:
            today = str(date.today())

            # 检查日期是否变更
            if self.request_data.get('date') != today:
                return ip, 0, self.daily_limit, self.daily_limit

            current_count = self.request_data['ips'].get(ip, 0)
            remaining = max(0, self.daily_limit - current_count)

            return ip, current_count, remaining, self.daily_limit


# 全局限制器实例（从环境变量读取配置）
daily_limit = int(os.getenv('IP_DAILY_LIMIT', '10'))
ip_limiter = IPRateLimiter(daily_limit=daily_limit)
prompt_limiter = PromptRateLimiter(max_repeat=5)


def generate_captcha_code():
    """生成8位随机验证码"""
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=8))


class NanoBananaApp:
    def __init__(self):
        # 从环境变量读取配置
        self.api_base_url = os.getenv('JIMENG_API_URL', 'https://jimeng1.duckcloud.fun').strip().rstrip('/')
        self.api_token = os.getenv('JIMENG_API_TOKEN', '').strip()
        self.model_name = os.getenv('JIMENG_MODEL', 'jimeng-4.5').strip()

        logger.info(f"API 配置已加载: {self.api_base_url}")
        logger.info(f"模型名称: {self.model_name}")
        if self.api_token:
            masked_token = '*' * (len(self.api_token) - 4) + self.api_token[-4:] if len(self.api_token) > 4 else "****"
            logger.info(f"API Token: {masked_token}")
        else:
            logger.warning("API Token 未配置！")

    def _get_quota_text(self, request):
        """获取配额显示文本"""
        ip, used, remaining, limit = ip_limiter.get_remaining(request)
        if remaining > 5:
            status = "🟢"
        elif remaining > 2:
            status = "🟡"
        elif remaining > 0:
            status = "🟠"
        else:
            status = "🔴"
        return f"{status} 今日剩余: {remaining}/{limit} 次 | IP: {ip}"

    def check_server_health(self):
        """检查 API 服务器状态"""
        try:
            response = requests.get(f"{self.api_base_url}/", timeout=5)
            if response.status_code in [200, 404]:
                return True, "✅ API 服务运行正常"
            else:
                return False, f"❌ 服务器返回错误: {response.status_code}"
        except requests.exceptions.RequestException as e:
            return False, f"❌ 无法连接到 API 服务: {str(e)}"

    def save_image_from_url(self, image_url):
        """从 URL 下载并保存图片"""
        try:
            response = requests.get(image_url, timeout=30)
            response.raise_for_status()

            # 创建输出目录
            output_dir = Path("generated_images")
            output_dir.mkdir(exist_ok=True)

            # 生成文件名
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            import random
            random_num = random.randint(1000, 9999)

            # 从 URL 中提取文件扩展名
            import re
            match = re.search(r'\.(png|jpg|jpeg|webp)$', image_url, re.IGNORECASE)
            ext = match.group(1) if match else 'png'

            filename = f"generated_{timestamp}_{random_num}.{ext}"
            filepath = output_dir / filename

            # 保存图片
            with open(filepath, 'wb') as f:
                f.write(response.content)

            logger.info(f"图片已下载并保存: {filepath}")
            return str(filepath)

        except Exception as e:
            logger.error(f"下载图片失败: {e}")
            return None

    def save_base64_image(self, image_data_dict):
        """保存 base64 编码的图片"""
        try:
            image_format = image_data_dict.get('format', 'png')
            base64_data = image_data_dict.get('data', '')

            # 创建输出目录
            output_dir = Path("generated_images")
            output_dir.mkdir(exist_ok=True)

            # 生成文件名
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            import random
            random_num = random.randint(1000, 9999)
            filename = f"generated_{timestamp}_{random_num}.{image_format}"
            filepath = output_dir / filename

            # 解码并保存
            image_bytes = base64.b64decode(base64_data)
            with open(filepath, 'wb') as f:
                f.write(image_bytes)

            logger.info(f"图片已保存: {filepath}")
            return str(filepath)

        except Exception as e:
            logger.error(f"保存图片失败: {e}")
            return None

    def text_to_image(
        self,
        prompt,
        negative_prompt,
        num_images,
        temperature,
        aspect_ratio,
        style,
        request: gr.Request,
        progress=gr.Progress()
    ):
        """文生图功能"""
        # IP限制检查
        allowed, msg, remaining = ip_limiter.check_and_record(request)
        if not allowed:
            gr.Warning(f"❌ {msg}")
            return [], self._get_quota_text(request)

        if not prompt.strip():
            gr.Warning("❌ 请输入提示词")
            return [], self._get_quota_text(request)

        # 提示词重复检查
        prompt_allowed, prompt_msg, prompt_count = prompt_limiter.check_prompt(request, prompt)
        if not prompt_allowed:
            gr.Warning(prompt_msg)
            return [], self._get_quota_text(request)

        logger.info(f"开始文生图: {prompt[:50]}... ({msg}, 剩余: {remaining})")

        # 检查服务器状态
        is_healthy, health_msg = self.check_server_health()
        if not is_healthy:
            gr.Error(health_msg)
            return [], self._get_quota_text(request)

        try:
            progress(0.1, desc="正在准备请求...")

            # 构建完整提示词
            full_prompt = prompt

            # 添加风格
            if style and style != "不限制":
                style_map = {
                    "no-style": "no specific style",
                    "3d-cute": "3D cute style",
                    "ghibli": "Studio Ghibli anime style",
                    "anime": "anime style",
                    "pixel-art": "pixel art style",
                    "disney": "Disney animation style",
                    "pixar": "Pixar 3D animation style",
                    "realistic": "photorealistic style",
                    "chibi-emoji": "chibi emoji sticker style",
                    "instax": "Instax polaroid photo style"
                }
                # 从界面选择的值中提取风格代码（去掉中文说明）
                style_code = style.split(' ')[0] if ' ' in style else style
                style_text = style_map.get(style_code, style_code)
                full_prompt = f"{full_prompt}, {style_text}"

            # 添加负向提示词
            if negative_prompt:
                full_prompt = f"{full_prompt}. Avoid: {negative_prompt}"

            # 处理宽高比参数
            final_aspect_ratio = "1:1"  # 默认方形
            if aspect_ratio and aspect_ratio != "不限制":
                final_aspect_ratio = aspect_ratio
                logger.info(f"宽高比设置: {final_aspect_ratio}")

            # 构建 API 请求
            payload = {
                "model": self.model_name,
                "prompt": full_prompt,
                "negativePrompt": negative_prompt or "",
                "ratio": final_aspect_ratio,
                "resolution": "2k"
            }

            api_url = f"{self.api_base_url}/v1/images/generations"
            logger.info(f"🚀 发送请求到: {api_url}")
            logger.info(f"📦 Payload: {json.dumps(payload, ensure_ascii=False)}")

            progress(0.3, desc="正在生成图片...")

            headers = {
                "Authorization": f"Bearer {self.api_token}",
                "Content-Type": "application/json"
            }

            response = requests.post(
                api_url,
                headers=headers,
                json=payload,
                timeout=120
            )

            logger.info(f"📡 响应状态码: {response.status_code}")

            progress(0.8, desc="正在处理响应...")

            if response.status_code == 200:
                result = response.json()
                images_data = result.get('data', [])

                if not images_data:
                    gr.Warning("⚠️  未生成图片")
                    return [], self._get_quota_text(request)

                # 返回4条记录，我们只取第一条
                if len(images_data) > 0:
                    img_item = images_data[0]  # 取第一条记录
                    if 'url' in img_item:
                        url = img_item['url']
                        filepath = self.save_image_from_url(url)
                        if filepath:
                            progress(1.0, desc="完成！")
                            gr.Info("✅ 成功生成图片")
                            return [filepath], self._get_quota_text(request)

                gr.Warning("⚠️  未能从响应中提取图片")
                return [], self._get_quota_text(request)
            else:
                error_msg = response.text
                logger.error(f"API 错误: {response.status_code} - {error_msg}")
                gr.Error(f"❌ 请求失败: HTTP {response.status_code}")
                return [], self._get_quota_text(request)

        except Exception as e:
            logger.exception(f"文生图异常: {e}")
            gr.Error(f"❌ 异常: {str(e)}")
            return [], self._get_quota_text(request)

    def image_to_image(
        self,
        input_image,
        prompt,
        negative_prompt,
        strength,
        temperature,
        aspect_ratio,
        style,
        request: gr.Request,
        progress=gr.Progress()
    ):
        """图生图功能"""
        # IP限制检查
        allowed, msg, remaining = ip_limiter.check_and_record(request)
        if not allowed:
            gr.Warning(f"❌ {msg}")
            return None, self._get_quota_text(request)

        if input_image is None:
            gr.Warning("❌ 请上传图片")
            return None, self._get_quota_text(request)

        if not prompt.strip():
            gr.Warning("❌ 请输入提示词")
            return None, self._get_quota_text(request)

        # 提示词重复检查
        prompt_allowed, prompt_msg, prompt_count = prompt_limiter.check_prompt(request, prompt)
        if not prompt_allowed:
            gr.Warning(prompt_msg)
            return None, self._get_quota_text(request)

        logger.info(f"开始图生图: {prompt[:50]}... ({msg}, 剩余: {remaining})")

        # 检查服务器状态
        is_healthy, health_msg = self.check_server_health()
        if not is_healthy:
            gr.Error(health_msg)
            return None, self._get_quota_text(request)

        try:
            progress(0.1, desc="正在处理图片...")

            # 将 PIL 图片转换为 base64
            img_byte_arr = io.BytesIO()
            if isinstance(input_image, str):
                with open(input_image, 'rb') as f:
                    img_byte_arr.write(f.read())
            else:
                input_image.save(img_byte_arr, format='JPEG')

            img_byte_arr.seek(0)
            image_base64 = base64.b64encode(img_byte_arr.read()).decode('utf-8')
            image_data_url = f"data:image/jpeg;base64,{image_base64}"

            progress(0.3, desc="正在合成图片...")

            # 构建完整提示词
            full_prompt = f"请基于提供的图片进行修改: {prompt}"

            # 添加风格
            if style and style != "不限制":
                style_map = {
                    "no-style": "不限制风格",
                    "3d-cute": "3D可爱风格",
                    "ghibli": "吉卜力动漫风格",
                    "anime": "动漫风格",
                    "pixel-art": "像素艺术风格",
                    "disney": "迪士尼动画风格",
                    "pixar": "皮克斯3D动画风格",
                    "realistic": "写实风格",
                    "chibi-emoji": "表情包风格",
                    "instax": "拍立得照片风格"
                }
                # 从界面选择的值中提取风格代码（去掉中文说明）
                style_code = style.split(' ')[0] if ' ' in style else style
                style_text = style_map.get(style_code, style_code)
                full_prompt = f"{full_prompt}, 风格: {style_text}"

            # 添加负向提示词
            if negative_prompt:
                full_prompt = f"{full_prompt}, 避免: {negative_prompt}"

            # 处理宽高比参数
            final_aspect_ratio = "1:1"  # 默认方形
            if aspect_ratio and aspect_ratio != "不限制":
                final_aspect_ratio = aspect_ratio

            # 构建合成 API 请求
            payload = {
                "model": self.model_name,
                "prompt": full_prompt,
                "images": [image_data_url],
                "ratio": final_aspect_ratio,
                "resolution": "2k"
            }

            api_url = f"{self.api_base_url}/v1/images/compositions"
            logger.info(f"🚀 发送图生图请求到: {api_url}")
            # 注意：base64 数据太长，日志中只显示前 100 个字符
            logged_payload = payload.copy()
            logged_payload['images'] = [image_data_url[:100] + "..."]
            logger.info(f"📦 Payload: {json.dumps(logged_payload, ensure_ascii=False)}")

            headers = {
                "Authorization": f"Bearer {self.api_token}",
                "Content-Type": "application/json"
            }

            response = requests.post(
                api_url,
                headers=headers,
                json=payload,
                timeout=120
            )

            logger.info(f"📡 响应状态码: {response.status_code}")

            progress(0.8, desc="正在处理响应...")

            if response.status_code == 200:
                result = response.json()
                images_data = result.get('data', [])

                if not images_data:
                    gr.Warning("⚠️  未生成图片")
                    return None, self._get_quota_text(request)

                # 返回4条记录，我们只取第一条
                if len(images_data) > 0:
                    img_item = images_data[0]  # 取第一条记录
                    if 'url' in img_item:
                        url = img_item['url']
                        filepath = self.save_image_from_url(url)
                        if filepath:
                            progress(1.0, desc="完成！")
                            gr.Info("✅ 图生图成功")
                            return filepath, self._get_quota_text(request)

                gr.Warning("⚠️  未能从响应中提取图片")
                return None, self._get_quota_text(request)
            else:
                error_msg = response.text
                logger.error(f"API 错误: {response.status_code} - {error_msg}")
                gr.Error(f"❌ 请求失败: HTTP {response.status_code}")
                return None, self._get_quota_text(request)

        except Exception as e:
            logger.exception(f"图生图异常: {e}")
            gr.Error(f"❌ 异常: {str(e)}")
            return None, self._get_quota_text(request)


def create_gradio_interface():
    """创建 Gradio 界面"""
    app = NanoBananaApp()

    # 显示当前配置（调试用）
    logger.info(f"Gradio 界面初始化，使用 API: {app.api_base_url}")

    def get_quota_display(request: gr.Request):
        """获取配额显示信息"""
        ip, used, remaining, limit = ip_limiter.get_remaining(request)
        if remaining > 5:
            status = "🟢"
        elif remaining > 2:
            status = "🟡"
        elif remaining > 0:
            status = "🟠"
        else:
            status = "🔴"
        return f"{status} 今日剩余: {remaining}/{limit} 次 | IP: {ip}"

    def get_quota_and_captcha(request: gr.Request):
        """获取配额显示信息和新验证码"""
        ip, used, remaining, limit = ip_limiter.get_remaining(request)
        if remaining > 5:
            status = "🟢"
        elif remaining > 2:
            status = "🟡"
        elif remaining > 0:
            status = "🟠"
        else:
            status = "🔴"

        new_captcha = generate_captcha_code()
        quota_text = f"{status} 今日剩余: {remaining}/{limit} 次 | IP: {ip} | 🔐 验证码: **{new_captcha}**"
        # 返回: 配额显示文本, 新验证码存储, 清空输入框, 隐藏文生图按钮, 隐藏图生图按钮
        return quota_text, new_captcha, "", gr.update(visible=False), gr.update(visible=False)

    with gr.Blocks(title="Nano Banana Pro") as demo:
        gr.Markdown("# 🎨 Nano Banana Pro")
        gr.Markdown("AI 驱动的文生图和图生图工具")

        # 验证码状态存储
        captcha_state = gr.State(value="")

        # 配额显示区域
        with gr.Row():
            quota_display = gr.Markdown(
                value="⏳ 正在获取配额信息...",
                elem_id="quota-display"
            )
            refresh_quota_btn = gr.Button("🔄 刷新", size="sm", scale=0)

        # 验证码验证区域
        with gr.Row():
            captcha_input = gr.Textbox(
                label="请输入上方验证码",
                placeholder="输入8位验证码",
                max_lines=1,
                scale=2
            )
            verify_btn = gr.Button("✅ 验证", variant="secondary", scale=0)

        # 验证码操作说明
        gr.Markdown("💡 **提示：** 请先在输入框中输入上方显示的8位验证码，然后点击「验证」按钮，验证通过后「生成图片」按钮才会显示。")

        with gr.Tabs():
            # Tab 1: 文生图
            with gr.TabItem("✨ 文生图"):
                with gr.Row():
                    with gr.Column():
                        text2img_prompt = gr.Textbox(
                            label="提示词 (Prompt)",
                            placeholder="描述你想要生成的图片，例如：一只可爱的小猫在花园里玩耍",
                            lines=3
                        )
                        text2img_negative = gr.Textbox(
                            label="负向提示词 (Negative Prompt)",
                            placeholder="描述你不想要的内容，例如：模糊、低质量",
                            lines=2
                        )

                        with gr.Row():
                            text2img_num = gr.Slider(
                                label="生成数量",
                                minimum=1,
                                maximum=4,
                                value=1,
                                step=1
                            )
                            text2img_temp = gr.Slider(
                                label="创造性",
                                minimum=0.0,
                                maximum=1.0,
                                value=0.7,
                                step=0.1
                            )

                        with gr.Row():
                            text2img_ratio = gr.Dropdown(
                                label="宽高比",
                                choices=["不限制", "1:1", "16:9", "9:16", "4:3", "3:4"],
                                value="不限制"
                            )
                            text2img_style = gr.Dropdown(
                                label="风格",
                                choices=[
                                    "不限制",
                                    "no-style (原图)",
                                    "3d-cute (3D可爱)",
                                    "ghibli (吉卜力)",
                                    "anime (动漫)",
                                    "pixel-art (像素风)",
                                    "disney (迪士尼)",
                                    "pixar (皮克斯)",
                                    "realistic (写实)",
                                    "chibi-emoji (表情包)",
                                    "instax (拍立得)"
                                ],
                                value="不限制"
                            )

                        text2img_btn = gr.Button("✨ 生成图片", variant="primary", size="lg", visible=False)

                        gr.Examples(
                            examples=[
                                ["一只可爱的橘猫在阳光下睡觉"],
                                ["未来科技城市，霓虹灯，赛博朋克风格"],
                                ["日本动漫风格的少女，樱花背景"],
                                ["油画风格的海边日落"],
                                ["A cute robot playing with a cat"],
                            ],
                            inputs=text2img_prompt
                        )

                    with gr.Column():
                        text2img_output = gr.Gallery(
                            label="生成的图片",
                            show_label=True,
                            columns=2,
                            rows=2,
                            object_fit="contain"
                        )

            # Tab 2: 图生图
            with gr.TabItem("🖼️ 图生图"):
                with gr.Row():
                    with gr.Column():
                        img2img_input = gr.Image(
                            label="上传图片",
                            type="pil",
                            sources=["upload", "clipboard"]
                        )
                        img2img_prompt = gr.Textbox(
                            label="修改提示词",
                            placeholder="描述你想要对图片进行的修改，例如：转换成动漫风格",
                            lines=3
                        )
                        img2img_negative = gr.Textbox(
                            label="负向提示词",
                            placeholder="描述你不想要的内容",
                            lines=2
                        )

                        with gr.Row():
                            img2img_strength = gr.Slider(
                                label="变换强度",
                                minimum=0.0,
                                maximum=1.0,
                                value=0.7,
                                step=0.1,
                                info="越高变化越大"
                            )
                            img2img_temp = gr.Slider(
                                label="创造性",
                                minimum=0.0,
                                maximum=1.0,
                                value=0.7,
                                step=0.1
                            )

                        with gr.Row():
                            img2img_ratio = gr.Dropdown(
                                label="宽高比",
                                choices=["不限制", "1:1", "16:9", "9:16", "4:3", "3:4"],
                                value="不限制"
                            )
                            img2img_style = gr.Dropdown(
                                label="风格",
                                choices=[
                                    "不限制",
                                    "no-style (原图)",
                                    "3d-cute (3D可爱)",
                                    "ghibli (吉卜力)",
                                    "anime (动漫)",
                                    "pixel-art (像素风)",
                                    "disney (迪士尼)",
                                    "pixar (皮克斯)",
                                    "realistic (写实)",
                                    "chibi-emoji (表情包)",
                                    "instax (拍立得)"
                                ],
                                value="不限制"
                            )

                        img2img_btn = gr.Button("🎨 生成图片", variant="primary", size="lg", visible=False)

                        gr.Examples(
                            examples=[
                                ["转换成动漫风格"],
                                ["添加夕阳和温暖的光线"],
                                ["转换成油画风格"],
                                ["让画面更加梦幻"],
                            ],
                            inputs=img2img_prompt
                        )

                    with gr.Column():
                        img2img_output = gr.Image(label="生成的图片")
                        copy_to_input_btn = gr.Button("📋 复制到输入区继续修改", variant="secondary")

                # 包装函数：图生图后重新生成验证码
                def img2img_with_captcha_reset(input_img, prompt, negative, strength, temp, ratio, style, request: gr.Request):
                    """图生图并重置验证码"""
                    # 调用原有的生成函数
                    result_img, quota_text = app.image_to_image(input_img, prompt, negative, strength, temp, ratio, style, request)

                    # 生成新的验证码
                    new_captcha = generate_captcha_code()
                    ip, used, remaining, limit = ip_limiter.get_remaining(request)
                    if remaining > 5:
                        status = "🟢"
                    elif remaining > 2:
                        status = "🟡"
                    elif remaining > 0:
                        status = "🟠"
                    else:
                        status = "🔴"
                    new_quota_text = f"{status} 今日剩余: {remaining}/{limit} 次 | IP: {ip} | 🔐 验证码: **{new_captcha}**"

                    # 返回: 图片, 配额显示, 新验证码, 清空输入框, 隐藏文生图按钮, 隐藏图生图按钮
                    return result_img, new_quota_text, new_captcha, "", gr.update(visible=False), gr.update(visible=False)

                img2img_btn.click(
                    fn=img2img_with_captcha_reset,
                    inputs=[
                        img2img_input,
                        img2img_prompt,
                        img2img_negative,
                        img2img_strength,
                        img2img_temp,
                        img2img_ratio,
                        img2img_style
                    ],
                    outputs=[img2img_output, quota_display, captcha_state, captcha_input, text2img_btn, img2img_btn],
                    show_progress=True
                )

                def copy_result_to_input(result_image_path):
                    if result_image_path:
                        return Image.open(result_image_path)
                    return None

                copy_to_input_btn.click(
                    fn=copy_result_to_input,
                    inputs=[img2img_output],
                    outputs=[img2img_input]
                )

            # Tab 3: 关于
            with gr.TabItem("ℹ️  关于"):
                gr.Markdown("""
                ### 🎨 Nano Banana Pro

                AI 驱动的图片生成工具

                **功能：**
                - ✨ 文生图：输入提示词生成图片
                - 🖼️ 图生图：上传图片并根据提示词进行修改

                **特性：**
                - 🚀 直连 API，响应快速
                - 🎨 支持多种艺术风格
                - 📐 支持多种图片尺寸
                - 💾 自动保存到本地
                - 📊 返回4张图片，自动选择第一张

                **使用限制：**
                - ⏰ 每个公网IP每日最多请求 10 次
                - 🔄 每日凌晨自动重置配额
                - 🚫 相同提示词连续使用超过5次将被拒绝

                **验证码机制：**
                - 🔐 每次页面刷新会生成新的8位随机验证码
                - ✅ 需要正确输入验证码后才能使用生成功能
                - 🔄 每次生成图片后验证码会自动刷新

                **重复请求拦截：**
                - 系统会自动检测并拦截相同提示词的重复请求
                - 当同一个提示词使用超过5次时，系统会拒绝请求
                - 建议修改提示词或添加不同描述来继续使用

                **技术架构：**
                - 前端：Gradio
                - 后端：Python + Requests

                **图片保存位置：** `generated_images/`

                **更新日志：**
                - v1.3: 恢复图生图功能，支持验证码保护
                - v1.2: 添加验证码反爬功能
                - v1.1: 禁用图生图功能，专注文生图体验

                """)

        # 包装函数：文生图后重新生成验证码
        def text2img_with_captcha_reset(prompt, negative, num, temp, ratio, style, request: gr.Request):
            """生成图片并重置验证码"""
            # 调用原有的生成函数
            images, quota_text = app.text_to_image(prompt, negative, num, temp, ratio, style, request)

            # 生成新的验证码
            new_captcha = generate_captcha_code()
            ip, used, remaining, limit = ip_limiter.get_remaining(request)
            if remaining > 5:
                status = "🟢"
            elif remaining > 2:
                status = "🟡"
            elif remaining > 0:
                status = "🟠"
            else:
                status = "🔴"
            new_quota_text = f"{status} 今日剩余: {remaining}/{limit} 次 | IP: {ip} | 🔐 验证码: **{new_captcha}**"

            # 返回: 图片, 配额显示, 新验证码, 清空输入框, 隐藏文生图按钮, 隐藏图生图按钮
            return images, new_quota_text, new_captcha, "", gr.update(visible=False), gr.update(visible=False)

        # 文生图按钮点击事件
        text2img_btn.click(
            fn=text2img_with_captcha_reset,
            inputs=[
                text2img_prompt,
                text2img_negative,
                text2img_num,
                text2img_temp,
                text2img_ratio,
                text2img_style
            ],
            outputs=[text2img_output, quota_display, captcha_state, captcha_input, text2img_btn, img2img_btn],
            show_progress=True
        )

        # 页面加载时获取配额信息和生成验证码
        demo.load(
            fn=get_quota_and_captcha,
            inputs=[],
            outputs=[quota_display, captcha_state, captcha_input, text2img_btn, img2img_btn]
        )

        # 刷新按钮 - 重新生成验证码
        refresh_quota_btn.click(
            fn=get_quota_and_captcha,
            inputs=[],
            outputs=[quota_display, captcha_state, captcha_input, text2img_btn, img2img_btn]
        )

        # 验证码验证函数
        def verify_captcha(user_input, stored_captcha):
            """验证用户输入的验证码"""
            if not user_input or not stored_captcha:
                gr.Warning("⚠️ 请输入验证码")
                return gr.update(visible=False), gr.update(visible=False)
            if user_input.strip().upper() == stored_captcha.upper():
                gr.Info("✅ 验证成功，可以生成图片了！")
                return gr.update(visible=True), gr.update(visible=True)
            else:
                gr.Warning("❌ 验证码错误，请重新输入")
                return gr.update(visible=False), gr.update(visible=False)

        # 验证按钮点击事件
        verify_btn.click(
            fn=verify_captcha,
            inputs=[captcha_input, captcha_state],
            outputs=[text2img_btn, img2img_btn]
        )

    return demo


if __name__ == "__main__":
    logger.info("=" * 60)
    logger.info("🎨 Nano Banana Pro")
    logger.info("=" * 60)
    logger.info("🚀 启动 Gradio Web 界面...")
    logger.info("📍 访问地址: http://localhost:7860")
    logger.info("📁 图片保存目录: generated_images/")
    logger.info("🤖 模型: jimeng-4.5")
    logger.info(f"🔒 IP限制: 每个公网IP每日 {ip_limiter.daily_limit} 次")
    logger.info(f"🚫 提示词重复限制: 相同提示词最多使用 {prompt_limiter.max_repeat} 次")
    logger.info("=" * 60)

    demo = create_gradio_interface()
    demo.launch(
        server_name="0.0.0.0",
        server_port=7860,
        share=False
    )
