#!/usr/bin/env python3
"""
Nano Banana Pro - Gradio Web Interface
基于 NanoBanana AI 的文生图和图生图 Web 界面
"""

import gradio as gr
import requests
import os
import base64
from datetime import datetime
from PIL import Image
import io
from pathlib import Path
import logging
from dotenv import load_dotenv

# 加载环境变量
load_dotenv()

# 基础日志配置
logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s] %(levelname)s: %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger('NanoBananaPro')


class NanoBananaApp:
    def __init__(self):
        # 从环境变量读取配置，如果没有则使用默认值
        self.api_base_url = os.getenv('NANOBANANA_API_URL', 'https://nanobananaai.duckcloud.fun')
        self.api_token = os.getenv('NANOBANANA_API_TOKEN', '1')

        logger.info(f"API 配置已加载: {self.api_base_url}")
        logger.info(f"API Token: {'*' * (len(self.api_token) - 4) + self.api_token[-4:]}")  # 隐藏部分 token

    def check_server_health(self):
        """检查 NanoBanana API 服务器状态"""
        try:
            response = requests.get(f"{self.api_base_url}/", timeout=5)
            if response.status_code in [200, 404]:
                return True, "✅ NanoBanana API 运行正常"
            else:
                return False, f"❌ 服务器返回错误: {response.status_code}"
        except requests.exceptions.RequestException as e:
            return False, f"❌ 无法连接到 NanoBanana API: {str(e)}"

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
        progress=gr.Progress()
    ):
        """文生图功能"""
        if not prompt.strip():
            gr.Warning("❌ 请输入提示词")
            return []

        logger.info(f"开始文生图: {prompt[:50]}...")

        # 检查服务器状态
        is_healthy, health_msg = self.check_server_health()
        if not is_healthy:
            gr.Error(health_msg)
            return []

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
            # 注意: NanoBanana 原生 API 使用 aspectRatio 而非 OpenAI 的 size 参数
            final_aspect_ratio = "1:1"  # 默认方形
            if aspect_ratio and aspect_ratio != "不限制":
                final_aspect_ratio = aspect_ratio
                logger.info(f"宽高比设置: {final_aspect_ratio}")

            # 构建 NanoBanana API 请求
            # 使用 OpenAI 兼容格式,由 worker.js 负责转换
            size_map = {
                "1:1": "1024x1024",
                "16:9": "1792x1024",
                "9:16": "1024x1792",
                "4:3": "1024x1024",
                "3:4": "1024x1024"
            }
            size = size_map.get(final_aspect_ratio, "1024x1024")

            payload = {
                "prompt": full_prompt,
                "size": size,
                "n": min(num_images, 4)
            }

            logger.info(f"发送请求 - AspectRatio: {final_aspect_ratio}, Size: {size}, Payload: {payload}")

            progress(0.3, desc="正在调用 NanoBanana AI 生成...")

            headers = {
                "Authorization": f"Bearer {self.api_token}",
                "Content-Type": "application/json"
            }

            response = requests.post(
                f"{self.api_base_url}/v1/images/generations",
                headers=headers,
                json=payload,
                timeout=120
            )

            progress(0.8, desc="正在处理响应...")

            if response.status_code == 200:
                result = response.json()
                images_data = result.get('data', [])

                if not images_data:
                    gr.Warning("⚠️  未生成图片")
                    return []

                # 保存并返回图片路径
                saved_images = []
                for img_item in images_data:
                    if 'url' in img_item:
                        url = img_item['url']
                        if url.startswith('http'):
                            filepath = self.save_image_from_url(url)
                            if filepath:
                                saved_images.append(filepath)
                        elif url.startswith('data:image'):
                            import re
                            match = re.match(r'data:image/([^;]+);base64,(.+)', url)
                            if match:
                                img_format, base64_data = match.groups()
                                img_data = {'format': img_format, 'data': base64_data}
                                filepath = self.save_base64_image(img_data)
                                if filepath:
                                    saved_images.append(filepath)
                    elif 'b64_json' in img_item:
                        img_data = {'format': 'png', 'data': img_item['b64_json']}
                        filepath = self.save_base64_image(img_data)
                        if filepath:
                            saved_images.append(filepath)

                progress(1.0, desc="完成！")
                gr.Info(f"✅ 成功生成 {len(saved_images)} 张图片")
                return saved_images
            else:
                error_msg = response.text
                logger.error(f"API 错误: {response.status_code} - {error_msg}")
                gr.Error(f"❌ 请求失败: HTTP {response.status_code}")
                return []

        except Exception as e:
            logger.exception(f"文生图异常: {e}")
            gr.Error(f"❌ 异常: {str(e)}")
            return []

    def image_to_image(
        self,
        input_image,
        prompt,
        negative_prompt,
        strength,
        temperature,
        aspect_ratio,
        style,
        progress=gr.Progress()
    ):
        """图生图功能"""
        if input_image is None:
            gr.Warning("❌ 请上传图片")
            return None

        if not prompt.strip():
            gr.Warning("❌ 请输入提示词")
            return None

        logger.info(f"开始图生图: {prompt[:50]}...")

        # 检查服务器状态
        is_healthy, health_msg = self.check_server_health()
        if not is_healthy:
            gr.Error(health_msg)
            return None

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

            progress(0.3, desc="正在调用 NanoBanana AI 生成...")

            # 构建完整提示词
            full_prompt = f"Based on the provided image, {prompt}"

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

            # 添加强度说明
            if strength < 0.3:
                full_prompt = f"{full_prompt}. Keep very close to the original image."
            elif strength > 0.7:
                full_prompt = f"{full_prompt}. Feel free to make significant creative changes."

            # 添加负向提示词
            if negative_prompt:
                full_prompt = f"{full_prompt}. Avoid: {negative_prompt}"

            # 构建多模态请求 - 修复: content 应该是字符串而不是数组
            # 因为后端 worker.js 期望 prompt 是字符串类型
            payload = {
                "model": "nano-banana-v1",
                "messages": [
                    {
                        "role": "user",
                        "content": full_prompt,
                        "image": f"data:image/jpeg;base64,{image_base64}"
                    }
                ],
                "stream": False
            }

            headers = {
                "Authorization": f"Bearer {self.api_token}",
                "Content-Type": "application/json"
            }

            response = requests.post(
                f"{self.api_base_url}/v1/chat/completions",
                headers=headers,
                json=payload,
                timeout=120
            )

            progress(0.8, desc="正在处理响应...")

            if response.status_code == 200:
                result = response.json()

                if "choices" in result and len(result["choices"]) > 0:
                    message = result["choices"][0].get("message", {})
                    content = message.get("content", "")

                    if isinstance(content, str):
                        import re
                        # 提取 HTTP URL
                        markdown_pattern = r'!\[.*?\]\((https?://[^)]+)\)'
                        matches = re.findall(markdown_pattern, content)

                        if matches:
                            image_url = matches[0]
                            logger.info(f"提取到图片 URL: {image_url}")
                            filepath = self.save_image_from_url(image_url)

                            if filepath:
                                progress(1.0, desc="完成！")
                                gr.Info("✅ 图生图成功")
                                return filepath
                        else:
                            # 提取 data URL
                            data_url_pattern = r'data:image/([^;]+);base64,([A-Za-z0-9+/=\n\r]+)'
                            matches = re.findall(data_url_pattern, content, re.DOTALL)

                            if matches:
                                image_format, base64_data = matches[0]
                                clean_data = base64_data.replace('\n', '').replace('\r', '').strip()
                                img_data = {'format': image_format, 'data': clean_data}
                                filepath = self.save_base64_image(img_data)

                                if filepath:
                                    progress(1.0, desc="完成！")
                                    gr.Info("✅ 图生图成功")
                                    return filepath

                gr.Warning("⚠️  未能从响应中提取图片")
                return None
            else:
                error_msg = response.text
                logger.error(f"API 错误: {response.status_code} - {error_msg}")
                gr.Error(f"❌ 请求失败: HTTP {response.status_code}")
                return None

        except Exception as e:
            logger.exception(f"图生图异常: {e}")
            gr.Error(f"❌ 异常: {str(e)}")
            return None


def create_gradio_interface():
    """创建 Gradio 界面"""
    app = NanoBananaApp()

    # 显示当前配置（调试用）
    logger.info(f"Gradio 界面初始化，使用 API: {app.api_base_url}")

    with gr.Blocks(title="Nano Banana Pro") as demo:
        gr.Markdown("# 🎨 Nano Banana Pro")
        gr.Markdown("基于 NanoBanana AI 的文生图和图生图工具")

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

                        text2img_btn = gr.Button("✨ 生成图片", variant="primary", size="lg")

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

                text2img_btn.click(
                    fn=app.text_to_image,
                    inputs=[
                        text2img_prompt,
                        text2img_negative,
                        text2img_num,
                        text2img_temp,
                        text2img_ratio,
                        text2img_style
                    ],
                    outputs=[text2img_output],
                    show_progress=True
                )

            # Tab 2: 图生图
            with gr.TabItem("🖼️  图生图"):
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

                        img2img_btn = gr.Button("🎨 生成图片", variant="primary", size="lg")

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

                img2img_btn.click(
                    fn=app.image_to_image,
                    inputs=[
                        img2img_input,
                        img2img_prompt,
                        img2img_negative,
                        img2img_strength,
                        img2img_temp,
                        img2img_ratio,
                        img2img_style
                    ],
                    outputs=[img2img_output],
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

                基于 [NanoBanana AI]的图片生成工具

                **功能：**
                - ✨ 文生图：输入提示词生成图片
                - 🖼️  图生图：基于图片和提示词生成新图片

                **特性：**
                - 🚀 直连 API，响应快速
                - 🎨 支持多种艺术风格
                - 📐 支持多种图片尺寸
                - 💾 自动保存到本地

                **技术架构：**
                - 前端：Gradio
                - API：NanoBanana AI
                - 模型：nano-banana-v1

                **图片保存位置：** `generated_images/`

                """)

    return demo


if __name__ == "__main__":
    logger.info("=" * 60)
    logger.info("🎨 Nano Banana Pro")
    logger.info("=" * 60)
    logger.info("🚀 启动 Gradio Web 界面...")
    logger.info("📍 访问地址: http://localhost:7860")
    logger.info("📁 图片保存目录: generated_images/")
    logger.info("=" * 60)

    demo = create_gradio_interface()
    demo.launch(
        server_name="0.0.0.0",
        server_port=7860,
        share=False
    )
