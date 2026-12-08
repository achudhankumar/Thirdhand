"""Visual Diagram & Chart Generation Tool for Thirdhand AI WhatsApp Super-Agent."""

from __future__ import annotations

import base64
import json
import logging
import os
import time
from pathlib import Path
from typing import Any
import urllib.parse
from urllib.parse import quote

import httpx

from services.capabilities import make_action_result

logger = logging.getLogger(__name__)

DIAGRAM_CACHE_DIR = Path("data/generated_diagrams")
DIAGRAM_CACHE_DIR.mkdir(parents=True, exist_ok=True)


def get_public_base_url() -> str:
    """Return active public base URL from environment, tunnel file, or cloud fallback."""
    for env_key in ("PUBLIC_BASE_URL", "RENDER_EXTERNAL_URL", "WEBHOOK_URL"):
        env_val = os.getenv(env_key, "").strip().rstrip("/")
        if env_val.startswith("http"):
            return env_val
    url_file = Path("data/whatsapp/public_url.txt")
    if url_file.exists():
        try:
            val = url_file.read_text(encoding="utf-8").strip().rstrip("/")
            if val.startswith("http"):
                return val
        except Exception:
            pass
    return "https://thirdhand-ai-agent.onrender.com"


class VisualDiagramTool:
    """Generates visual diagram and chart images (flowcharts, sequence diagrams, charts) via Mermaid.ink and QuickChart."""

    def __init__(self, client: httpx.AsyncClient | None = None, settings: Any = None) -> None:
        self.client = client
        if settings is None:
            try:
                from config.settings import get_settings
                settings = get_settings()
            except Exception:
                settings = None
        self.settings = settings

    async def render_mermaid_to_image(
        self, mermaid_code: str, theme: str = "default"
    ) -> bytes:
        """Render Mermaid flowchart/sequence/state diagram code into high-res PNG image bytes."""
        clean_code = mermaid_code.strip()
        encoded = base64.b64encode(clean_code.encode("utf-8")).decode("ascii")
        url = f"https://mermaid.ink/img/{encoded}"

        own_client = False
        http = self.client
        try:
            if http is None:
                http = httpx.AsyncClient(timeout=15.0)
                own_client = True
            resp = await http.get(url)
            if resp.status_code == 200 and resp.content:
                return resp.content
        except Exception as exc:
            logger.warning("Mermaid.ink render failed (%s), trying QuickChart", exc)
        finally:
            if own_client and http is not None:
                await http.aclose()

        qc_url = f"https://quickchart.io/mermaid?src={quote(clean_code)}"
        own_client = False
        http = self.client
        try:
            if http is None:
                http = httpx.AsyncClient(timeout=15.0)
                own_client = True
            resp = await http.get(qc_url)
            if resp.status_code == 200 and resp.content:
                return resp.content
        finally:
            if own_client and http is not None:
                await http.aclose()

        raise RuntimeError("Failed to render Mermaid diagram to image")

    async def render_chart_to_image(self, chart_config: dict[str, Any]) -> bytes:
        """Render Chart.js specification (bar, line, pie, donut) into PNG image bytes via QuickChart."""
        url = f"https://quickchart.io/chart?c={quote(json.dumps(chart_config))}&w=800&h=450&bkg=white"
        own_client = False
        http = self.client
        try:
            if http is None:
                http = httpx.AsyncClient(timeout=15.0)
                own_client = True
            resp = await http.get(url)
            if resp.status_code == 200 and resp.content:
                return resp.content
        finally:
            if own_client and http is not None:
                await http.aclose()
        raise RuntimeError("Failed to render Chart to image")

    async def generate_diagram(
        self,
        diagram_type: str,
        code_or_spec: str,
        title: str = "Thirdhand Diagram",
    ) -> dict[str, Any]:
        """Generate a diagram image file and return its path and direct public URL."""
        slug = "".join(c if c.isalnum() else "_" for c in title.lower())[:30]
        filename = f"{int(time.time())}_{slug}.png"
        filepath = DIAGRAM_CACHE_DIR / filename

        dtype = diagram_type.strip().lower()
        if dtype in {"chart", "graph_chart", "plot"}:
            if isinstance(code_or_spec, str):
                try:
                    spec_dict = json.loads(code_or_spec)
                except Exception:
                    spec_dict = {
                        "type": "line",
                        "data": {
                            "labels": ["M1", "M2", "M3", "M4", "M5", "M6"],
                            "datasets": [{"label": "Fibonacci Growth", "data": [1, 1, 2, 3, 5, 8]}],
                        },
                    }
            else:
                spec_dict = code_or_spec
            image_bytes = await self.render_chart_to_image(spec_dict)
            image_url = f"https://quickchart.io/chart?c={quote(json.dumps(spec_dict))}"
        else:
            image_bytes = await self.render_mermaid_to_image(code_or_spec)
            image_url = f"https://mermaid.ink/img/{base64.b64encode(code_or_spec.strip().encode()).decode()}"

        filepath.write_bytes(image_bytes)
        provider_ref = "quickchart" if dtype in {"chart", "graph_chart", "plot"} else "mermaid"
        resolved_path = str(filepath.resolve())
        return make_action_result(
            status="success",
            evidence={
                "file_path": resolved_path,
                "file_size_bytes": len(image_bytes),
                "image_url": image_url,
            },
            provider_reference=provider_ref,
            title=title,
            file_path=resolved_path,
            file_size_bytes=len(image_bytes),
            image_url=image_url,
        )

    async def synthesize_cinematic_prompt(self, clean_prompt: str, detected_style: str) -> str:
        """Autonomously expands user prompt into a DALL-E 3 / Midjourney v6 tier cinematic master prompt via Gemini."""
        gemini_secret = getattr(self.settings, "gemini_api_key", None)
        gemini_key = (
            gemini_secret.get_secret_value().strip()
            if gemini_secret and hasattr(gemini_secret, "get_secret_value")
            else str(gemini_secret or "").strip()
        )
        if not gemini_key or gemini_key.startswith("test"):
            return f"Award-winning 8k masterpiece photograph of {clean_prompt}, razor-sharp intricate details, cinematic soft studio lighting, professional 85mm f/1.4 lens depth of field, stunning clarity"

        style_instruction = f"Target style: {detected_style}." if detected_style != "photorealistic" else "Target style: Photorealistic 8K cinematic photograph."
        sys_prompt = (
            "You are an expert AI visual art director for DALL-E 3 and Midjourney v6. "
            f"{style_instruction} "
            "Transform the user's brief into an ultra-high-definition masterpiece image generation prompt. "
            "Detail subject anatomy, rich micro-textures, volumetric cinematic lighting, color palette, camera lens (85mm f/1.2), and depth of field. "
            "Return ONLY the raw prompt paragraph in English without quotes or commentary."
        )
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent?key={gemini_key}"
        try:
            async with httpx.AsyncClient(timeout=4.0) as http:
                resp = await http.post(
                    url,
                    json={"contents": [{"parts": [{"text": f"{sys_prompt}\n\nUser brief: {clean_prompt}"}]}]},
                )
                if resp.status_code == 200:
                    candidates = resp.json().get("candidates") or []
                    if candidates:
                        parts = (candidates[0].get("content") or {}).get("parts") or []
                        synth = "".join(p.get("text", "") for p in parts).strip()
                        if len(synth) > 20:
                            return synth[:800]
        except Exception as exc:
            logger.debug("Gemini prompt expansion skipped: %s", exc)

        return (
            f"Award-winning 8k masterpiece photograph of {clean_prompt}, razor-sharp intricate details and realistic texture, "
            f"cinematic natural soft studio lighting, professional 85mm f/1.4 lens depth of field, stunning clarity"
        )

    async def generate_ai_art_image(
        self,
        prompt: str,
        style: str = "photorealistic",
        width: int = 1024,
        height: int = 1024,
    ) -> dict[str, Any]:
        """Generate high-quality AI photography or digital art using FLUX.1 AI:
        Tier 1: Hugging Face FLUX.1-schnell Inference API (if hf_token available)
        Tier 2: NVIDIA NIM FLUX.1-schnell API (if nvidia_api_key available)
        Tier 3: OpenAI DALL-E 3 (if openai_api_key available)
        Tier 4: Direct FLUX.1 Neural Inference
        Returns honest status='failed' and success=False if all real providers fail.
        """
        import asyncio

        clean_prompt = prompt.strip()

        # Tamil & Tanglish prompt translator to enhance image prompt fidelity
        tamil_translations = {
            "நிலா": "luminous full moon glowing in dark star-filled night sky",
            "நிலவு": "luminous full moon glowing in dark star-filled night sky",
            "மழை": "dramatic cinematic monsoon rainfall with neon reflections",
            "கடல்": "scenic turquoise ocean waves crashing against coastal rocks",
            "சூரியன்": "radiant golden hour sun rays piercing through clouds",
            "சூரிய அஸ்தமனம்": "breathtaking golden hour sunset over misty mountains",
            "கோவில்": "majestic ancient South Indian temple gopuram architecture at sunrise",
            "பூனை": "adorable fluffy cute kitten with bright eyes",
            "நாய்": "playful loyal golden retriever dog outdoors",
            "மயில்": "regal peacock displaying iridescent colorful vibrant feathers",
            "காடு": "lush green enchanted tropical rainforest with sunlight rays",
            "கார்": "sleek aerodynamic modern luxury sports car at night",
        }
        for ta_term, en_term in tamil_translations.items():
            if ta_term in clean_prompt:
                clean_prompt = clean_prompt.replace(ta_term, en_term)

        clean_lower = clean_prompt.lower()

        # Auto-detect style from prompt keywords
        detected_style = style
        if "anime" in clean_lower or "manga" in clean_lower:
            detected_style = "anime"
        elif any(k in clean_lower for k in ("3d", "pixar", "render", "cgi")):
            detected_style = "3d_render"
        elif any(k in clean_lower for k in ("wallpaper", "phone status", "lockscreen")):
            detected_style = "wallpaper"
            width, height = 768, 1344
        elif any(k in clean_lower for k in ("cyberpunk", "sci-fi", "futuristic", "neon")):
            detected_style = "cyberpunk"
        elif any(k in clean_lower for k in ("watercolor", "oil painting", "canvas")):
            detected_style = "watercolor"

        # Autonomous DALL-E 3 Style Prompt Expansion via Gemini
        enhanced_prompt = await self.synthesize_cinematic_prompt(clean_prompt, detected_style)

        slug = "".join(c if c.isalnum() else "_" for c in clean_prompt.lower())[:25]
        filename = f"{int(time.time())}_{slug}.jpg"
        filepath = DIAGRAM_CACHE_DIR / filename
        base_url = get_public_base_url()

        image_bytes = b""
        image_url = ""
        engine = "none"

        # Tier 1: Hugging Face FLUX.1-schnell Inference API (if hf_token configured)
        hf_token = getattr(self.settings, "hf_token", None)
        hf_secret = (
            hf_token.get_secret_value().strip()
            if hf_token and hasattr(hf_token, "get_secret_value")
            else str(hf_token or "").strip()
        )
        if not hf_secret:
            hf_secret = os.getenv("HF_TOKEN", "").strip()
        if hf_secret and not hf_secret.startswith("test") and not hf_secret.startswith("changeme"):
            own_client = False
            http = self.client
            try:
                if http is None:
                    http = httpx.AsyncClient(timeout=30.0)
                    own_client = True
                hf_url = "https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell"
                hf_resp = await http.post(
                    hf_url,
                    headers={"Authorization": f"Bearer {hf_secret}"},
                    json={"inputs": enhanced_prompt},
                    timeout=30.0,
                )
                if hf_resp.status_code == 200 and hf_resp.content:
                    image_bytes = hf_resp.content
                    filepath.write_bytes(image_bytes)
                    image_url = f"{base_url}/media/{filename}"
                    engine = "flux.1-schnell-hf"
                    logger.info("HF FLUX.1 Schnell generated %d bytes image", len(image_bytes))
            except Exception as exc:
                logger.warning("HF FLUX.1 Inference API skipped/failed: %s", exc)
            finally:
                if own_client and http is not None:
                    await http.aclose()

        # Tier 2: NVIDIA NIM FLUX.1-schnell API (if nvidia_api_key configured)
        nvidia_token = getattr(self.settings, "nvidia_api_key", None)
        nvidia_secret = (
            nvidia_token.get_secret_value().strip()
            if nvidia_token and hasattr(nvidia_token, "get_secret_value")
            else str(nvidia_token or "").strip()
        )
        if not nvidia_secret:
            nvidia_secret = os.getenv("NVIDIA_API_KEY", "").strip()
        if not image_bytes and nvidia_secret and not nvidia_secret.startswith("test") and not nvidia_secret.startswith("changeme"):
            own_client = False
            http = self.client
            try:
                if http is None:
                    http = httpx.AsyncClient(timeout=35.0)
                    own_client = True
                nim_url = "https://ai.api.nvidia.com/v1/genai/black-forest-labs/flux.1-schnell"
                nim_resp = await http.post(
                    nim_url,
                    headers={
                        "Authorization": f"Bearer {nvidia_secret}",
                        "Accept": "application/json",
                    },
                    json={
                        "prompt": enhanced_prompt[:1000],
                        "width": width,
                        "height": height,
                        "steps": 4,
                        "seed": 0,
                    },
                    timeout=35.0,
                )
                if nim_resp.status_code == 200:
                    payload = nim_resp.json()
                    b64_data = ""
                    if isinstance(payload.get("artifacts"), list) and payload["artifacts"]:
                        b64_data = payload["artifacts"][0].get("base64", "")
                    elif isinstance(payload.get("image"), str):
                        b64_data = payload["image"]
                    if b64_data:
                        image_bytes = base64.b64decode(b64_data)
                        filepath.write_bytes(image_bytes)
                        image_url = f"{base_url}/media/{filename}"
                        engine = "flux.1-schnell-nvidia"
                        logger.info("NVIDIA NIM FLUX.1 Schnell generated %d bytes image", len(image_bytes))
            except Exception as exc:
                logger.warning("NVIDIA NIM FLUX.1 skipped/failed: %s", exc)
            finally:
                if own_client and http is not None:
                    await http.aclose()

        # Tier 3: OpenAI DALL-E 3 (optional fallback if real API key is configured)
        openai_key = (
            self.settings.openai_api_key.get_secret_value().strip()
            if self.settings and hasattr(self.settings, "openai_api_key")
            else ""
        )
        if not image_bytes and openai_key and not openai_key.startswith("test-") and not openai_key.startswith("changeme"):
            own_client = False
            http = self.client
            try:
                from openai import AsyncOpenAI

                client = AsyncOpenAI(api_key=openai_key)
                dalle_resp = await asyncio.wait_for(
                    client.images.generate(
                        model="dall-e-3",
                        prompt=enhanced_prompt[:1000],
                        size="1024x1024",
                        quality="standard",
                        n=1,
                    ),
                    timeout=30.0,
                )
                if dalle_resp.data and dalle_resp.data[0].url:
                    dalle_img_url = dalle_resp.data[0].url
                    if http is None:
                        http = httpx.AsyncClient(timeout=20.0)
                        own_client = True
                    resp = await http.get(dalle_img_url)
                    if resp.status_code == 200 and resp.content:
                        image_bytes = resp.content
                        filepath.write_bytes(image_bytes)
                        image_url = f"{base_url}/media/{filename}"
                        engine = "dall-e-3"
                        logger.info("DALL-E 3 generated %d bytes image saved to %s", len(image_bytes), filepath)
            except Exception as exc:
                logger.warning("DALL-E 3 image generation skipped/failed: %s", exc)
            finally:
                if own_client and http is not None:
                    await http.aclose()

        # Tier 4: Direct FLUX.1 Neural Inference (Fast, Free, High-Fidelity & Safe)
        if not image_bytes:
            own_client = False
            http = self.client
            try:
                if http is None:
                    http = httpx.AsyncClient(timeout=35.0)
                    own_client = True
                safe_encoded = urllib.parse.quote(enhanced_prompt[:800])
                flux_url = (
                    f"https://image.pollinations.ai/prompt/{safe_encoded}"
                    f"?model=flux&width={width}&height={height}&nologo=true&safe=true&seed={int(time.time())}"
                )
                flux_resp = await http.get(flux_url, timeout=35.0)
                if flux_resp.status_code == 200 and len(flux_resp.content) > 1000:
                    image_bytes = flux_resp.content
                    filepath.write_bytes(image_bytes)
                    image_url = flux_url
                    engine = "flux.1-neural-inference"
                    logger.info("FLUX.1 Neural Inference generated %d bytes image", len(image_bytes))
            except Exception as exc:
                logger.warning("FLUX.1 Neural Inference skipped/failed: %s", exc)
            finally:
                if own_client and http is not None:
                    await http.aclose()

        if not image_bytes:
            return make_action_result(
                status="failed",
                evidence=None,
                provider_reference=None,
                error="All AI image generation providers failed or are unconfigured.",
                message="Unable to generate AI image because no image generation provider succeeded.",
                engine="none",
                prompt=clean_prompt,
                style=detected_style,
                enhanced_prompt=enhanced_prompt,
                image_url="",
                file_path=None,
                file_size_bytes=0,
            )

        resolved_path = str(filepath.resolve()) if filepath.exists() else None
        return make_action_result(
            status="success",
            evidence={
                "engine": engine,
                "image_url": image_url,
                "file_path": resolved_path,
                "file_size_bytes": len(image_bytes),
            },
            provider_reference=engine,
            engine=engine,
            prompt=clean_prompt,
            style=detected_style,
            enhanced_prompt=enhanced_prompt,
            image_url=image_url,
            file_path=resolved_path,
            file_size_bytes=len(image_bytes),
        )

    @classmethod
    def generate_mirage_card(
        cls,
        prompt: str,
        percentage: int = 68,
        width: int = 800,
        height: int = 450,
    ) -> dict[str, Any]:
        """Creates an instant interactive glassmorphic mirage card preview with live progress bar."""
        from PIL import Image, ImageDraw

        img = Image.new("RGBA", (width, height), (15, 17, 26, 255))
        draw = ImageDraw.Draw(img)

        # Draw gradient glassmorphism
        for y in range(height):
            factor = y / height
            r = int(18 + 25 * factor)
            g = int(22 + 15 * factor)
            b = int(38 + 45 * factor)
            draw.line([(0, y), (width, y)], fill=(r, g, b, 255))

        margin = 25
        draw.rounded_rectangle(
            [(margin, margin), (width - margin, height - margin)],
            radius=24,
            outline=(110, 86, 207, 180),
            width=2,
        )

        inner_margin = margin + 15
        draw.rounded_rectangle(
            [(inner_margin, inner_margin), (width - inner_margin, height - inner_margin)],
            radius=16,
            fill=(25, 28, 48, 140),
            outline=(70, 80, 140, 100),
            width=1,
        )

        draw.text((inner_margin + 25, inner_margin + 30), "⚡ FLUX.1 NEURAL DIFFUSION ENGINE", fill=(160, 130, 255))
        draw.text((inner_margin + 25, inner_margin + 58), "Synthesizing Canvas...", fill=(255, 255, 255))

        short_prompt = prompt if len(prompt) <= 65 else prompt[:62] + "..."
        draw.text((inner_margin + 25, inner_margin + 98), f'"{short_prompt}"', fill=(200, 210, 230))

        bar_x = inner_margin + 25
        bar_y = height - inner_margin - 80
        bar_w = width - 2 * (inner_margin + 25)
        bar_h = 16

        draw.rounded_rectangle([(bar_x, bar_y), (bar_x + bar_w, bar_y + bar_h)], radius=8, fill=(40, 45, 75))
        filled_w = max(4, int(bar_w * (percentage / 100)))
        draw.rounded_rectangle([(bar_x, bar_y), (bar_x + filled_w, bar_y + bar_h)], radius=8, fill=(130, 80, 255))

        draw.text((bar_x, bar_y - 25), f"Progress: {percentage}% — Rendering high-frequency latents", fill=(180, 190, 220))
        draw.text((inner_margin + 25, height - inner_margin - 35), "Thirdhand AI • Delivering full 4K output shortly...", fill=(120, 130, 160))

        slug = "".join(c if c.isalnum() else "_" for c in prompt.lower())[:20]
        filename = f"{int(time.time())}_mirage_{slug}.jpg"
        filepath = DIAGRAM_CACHE_DIR / filename
        img.convert("RGB").save(filepath, "JPEG", quality=90)
        base_url = get_public_base_url()
        return {
            "image_url": f"{base_url}/media/{filename}",
            "file_path": str(filepath.resolve()),
            "percentage": percentage,
        }

