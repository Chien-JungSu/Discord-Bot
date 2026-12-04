"""免費多後端自動容錯 AI 生圖服務 (`services.image_gen`)。

設計重點：
- 純 `aiohttp` 實作：不依賴額外大型 SDK，冷啟動零常駐記憶體開銷。
- 雙後端自動容錯（Failover）：
  1. 優先使用 Cloudflare Workers AI（每日免費 10,000 Neurons，支援 `@cf/black-forest-labs/flux-1-schnell`）。
  2. Cloudflare 未設定、逾時或額度耗盡時，自動切換至 NVIDIA NIM（沿用 `NVIDIA_API_KEY`，支援 `black-forest-labs/flux.1-schnell` / `flux.1-dev`）。
- 安全與防呆：magic bytes 驗證圖片格式、單檔大小上限檢查、事件迴圈安全並發鎖、`cogs.tls` SSL 憑證驗證與 `cogs.sanitize.redact_secrets` 錯誤脫敏。
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import os
from typing import Any, Dict, List, Optional, Tuple

import aiohttp

from cogs.sanitize import redact_secrets
from cogs.tls import create_verified_ssl_context


# ---------- 可調常數 ----------
ASPECT_RATIO_SIZES: Dict[str, Tuple[int, int]] = {
    "1:1": (1024, 1024),
    "16:9": (1344, 768),
    "9:16": (768, 1344),
    "4:3": (1152, 896),
    "3:4": (896, 1152),
}

DEFAULT_CLOUDFLARE_MODEL = "@cf/black-forest-labs/flux-1-schnell"
DEFAULT_NVIDIA_MODEL = "black-forest-labs/flux.1-schnell"
MAX_PROMPT_CHARS = 1000
MAX_IMAGE_BYTES = 8 * 1024 * 1024
REQUEST_TIMEOUT = 45.0

_IMAGE_GEN_SEMAPHORE: Optional[asyncio.Semaphore] = None
_IMAGE_GEN_SEMAPHORE_LOOP: Optional[asyncio.AbstractEventLoop] = None


def _get_image_gen_semaphore() -> Optional[asyncio.Semaphore]:
    """取得綁定於當前事件迴圈的並發限流 Semaphore（避免跨 loop 測試錯誤）。"""
    global _IMAGE_GEN_SEMAPHORE, _IMAGE_GEN_SEMAPHORE_LOOP
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    if _IMAGE_GEN_SEMAPHORE is None or _IMAGE_GEN_SEMAPHORE_LOOP is not loop:
        _IMAGE_GEN_SEMAPHORE = asyncio.Semaphore(2)
        _IMAGE_GEN_SEMAPHORE_LOOP = loop
    return _IMAGE_GEN_SEMAPHORE


def _detect_image_format(data: bytes) -> Tuple[str, str]:
    """依二進位檔案魔術位元組判斷圖片格式，回傳 `(副檔名, MIME)`；無效回傳空字串對。"""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 12:
        return ("", "")
    raw = bytes(data)
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("png", "image/png")
    if raw.startswith(b"\xff\xd8\xff"):
        return ("jpg", "image/jpeg")
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ("webp", "image/webp")
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return ("gif", "image/gif")
    return ("", "")


def _decode_base64_image(b64_text: Any) -> bytes:
    """安全解碼 base64 字串（相容 data URL 前綴）。"""
    if not isinstance(b64_text, str):
        raise ValueError("圖片資料不是有效的 base64 字串")
    cleaned = b64_text.strip()
    if not cleaned:
        raise ValueError("圖片 base64 資料為空")
    if cleaned.startswith("data:") and "," in cleaned:
        cleaned = cleaned.split(",", 1)[1].strip()
    try:
        return base64.b64decode(cleaned, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"base64 解碼失敗：{exc}") from exc


def _validate_image_bytes(raw: bytes, *, provider_label: str) -> Tuple[bytes, str, str]:
    """檢查生成圖片大小與格式合法性。"""
    if not raw:
        raise ValueError(f"{provider_label} 回傳空的圖片資料")
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError(f"{provider_label} 產生的圖片超過大小上限（{len(raw)} bytes）")
    ext, mime = _detect_image_format(raw)
    if not ext:
        raise ValueError(f"{provider_label} 回傳內容不是有效的圖片格式（PNG/JPG/WebP/GIF）")
    return raw, ext, mime


def _create_http_session() -> aiohttp.ClientSession:
    """建立啟用 TLS 憑證驗證與統一逾時設定的 aiohttp ClientSession。"""
    connector = aiohttp.TCPConnector(ssl=create_verified_ssl_context())
    timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
    return aiohttp.ClientSession(connector=connector, timeout=timeout)


def _normalize_aspect_ratio(aspect_ratio: str) -> Tuple[str, int, int]:
    """正規化長寬比字串並回傳 `(ratio, width, height)`。"""
    key = str(aspect_ratio or "").strip()
    if key not in ASPECT_RATIO_SIZES:
        key = "1:1"
    width, height = ASPECT_RATIO_SIZES[key]
    return key, width, height


def _sanitize_error_text(text: Any, *secrets: str) -> str:
    """同時透過 redact_secrets 與實際金鑰比對進行錯誤訊息脫敏。"""
    cleaned = redact_secrets(text)
    for sec in secrets:
        s = str(sec or "").strip()
        if s and len(s) >= 6:
            cleaned = cleaned.replace(s, "[REDACTED]")
    return cleaned


async def _generate_via_cloudflare(
    session: aiohttp.ClientSession,
    prompt: str,
    width: int,
    height: int,
    account_id: str,
    api_token: str,
    model: str,
) -> Tuple[bytes, str, str]:
    """呼叫 Cloudflare Workers AI REST API 生成圖片。"""
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}"
    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
        "Accept": "application/json, image/jpeg, image/png, image/webp",
    }
    payload: Dict[str, Any] = {
        "prompt": prompt,
        "steps": 4,
    }
    # 非 flux-1-schnell 模型（例如 SDXL 系列）可安全帶入寬高參數
    if "flux-1-schnell" not in model.lower():
        payload["width"] = width
        payload["height"] = height

    async with session.post(url, headers=headers, json=payload) as resp:
        status = getattr(resp, "status", 0)
        content_type = str(getattr(resp, "headers", {}).get("Content-Type", "") or "").lower()
        if status != 200:
            err_body = ""
            try:
                err_body = (await resp.text())[:300]
            except Exception:
                pass
            raise RuntimeError(f"Cloudflare API HTTP {status}: {_sanitize_error_text(err_body, api_token, account_id)}")

        if "application/json" in content_type or "text/json" in content_type:
            data = await resp.json(content_type=None)
            if not isinstance(data, dict):
                raise ValueError("Cloudflare JSON 回應格式錯誤")
            if data.get("success") is False:
                errors = data.get("errors") or data.get("messages") or "未知錯誤"
                raise RuntimeError(f"Cloudflare API 失敗：{_sanitize_error_text(errors, api_token, account_id)}")
            result_obj = data.get("result")
            b64_img = result_obj.get("image") if isinstance(result_obj, dict) else data.get("image")
            raw = _decode_base64_image(b64_img)
            return _validate_image_bytes(raw, provider_label="Cloudflare Workers AI")

        raw = await resp.read()
        return _validate_image_bytes(raw, provider_label="Cloudflare Workers AI")


async def _generate_via_nvidia(
    session: aiohttp.ClientSession,
    prompt: str,
    width: int,
    height: int,
    api_key: str,
    model: str,
) -> Tuple[bytes, str, str]:
    """呼叫 NVIDIA NIM GenAI REST API 生成圖片。"""
    url = f"https://ai.api.nvidia.com/v1/genai/{model}"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if "schnell" in model.lower():
        payload: Dict[str, Any] = {
            "prompt": prompt,
            "width": width,
            "height": height,
            "steps": 4,
            "seed": 0,
        }
    else:
        payload = {
            "prompt": prompt,
            "mode": "base",
            "cfg_scale": 3.5,
            "width": width,
            "height": height,
            "steps": 28,
            "seed": 0,
        }

    async with session.post(url, headers=headers, json=payload) as resp:
        status = getattr(resp, "status", 0)
        if status != 200:
            err_body = ""
            try:
                err_body = (await resp.text())[:300]
            except Exception:
                pass
            raise RuntimeError(f"NVIDIA NIM API HTTP {status}: {_sanitize_error_text(err_body, api_key)}")

        data = await resp.json(content_type=None)
        if not isinstance(data, dict):
            raise ValueError("NVIDIA NIM JSON 回應格式錯誤")

        b64_img: Any = None
        artifacts = data.get("artifacts")
        if isinstance(artifacts, list) and artifacts and isinstance(artifacts[0], dict):
            b64_img = artifacts[0].get("base64")
        if not b64_img:
            data_items = data.get("data")
            if isinstance(data_items, list) and data_items and isinstance(data_items[0], dict):
                b64_img = data_items[0].get("b64_json") or data_items[0].get("base64")
        if not b64_img:
            b64_img = data.get("image")

        raw = _decode_base64_image(b64_img)
        return _validate_image_bytes(raw, provider_label="NVIDIA NIM")


async def generate_image(
    prompt: str,
    *,
    aspect_ratio: str = "1:1",
) -> Dict[str, Any]:
    """使用雙後端容錯鏈生成圖片（Cloudflare Workers AI 優先，失敗自動切換 NVIDIA NIM）。"""
    clean_prompt = str(prompt or "").strip()
    if not clean_prompt:
        return {"ok": False, "error": "請提供生圖描述內容（prompt）。"}
    if len(clean_prompt) > MAX_PROMPT_CHARS:
        clean_prompt = clean_prompt[:MAX_PROMPT_CHARS].rstrip()

    ratio, width, height = _normalize_aspect_ratio(aspect_ratio)

    cf_account_id = (os.getenv("CLOUDFLARE_ACCOUNT_ID") or "").strip()
    cf_api_token = (os.getenv("CLOUDFLARE_API_TOKEN") or "").strip()
    cf_model = (os.getenv("CLOUDFLARE_IMAGE_MODEL") or DEFAULT_CLOUDFLARE_MODEL).strip() or DEFAULT_CLOUDFLARE_MODEL

    nv_api_key = (os.getenv("NVIDIA_API_KEY") or "").strip()
    nv_model = (os.getenv("NVIDIA_IMAGE_MODEL") or DEFAULT_NVIDIA_MODEL).strip() or DEFAULT_NVIDIA_MODEL

    has_cf = bool(cf_account_id and cf_api_token)
    has_nv = bool(nv_api_key)
    if not has_cf and not has_nv:
        return {
            "ok": False,
            "error": (
                "尚未設定免費生圖服務金鑰。請於環境變數設定 "
                "`CLOUDFLARE_ACCOUNT_ID` 與 `CLOUDFLARE_API_TOKEN`（每日免費 10,000 Neurons），"
                "或設定 `NVIDIA_API_KEY` 作為生圖後端。"
            ),
        }

    sem = _get_image_gen_semaphore()

    async def _run_backends() -> Dict[str, Any]:
        errors: List[str] = []
        async with _create_http_session() as session:
            if has_cf:
                try:
                    raw, ext, mime = await _generate_via_cloudflare(
                        session,
                        clean_prompt,
                        width,
                        height,
                        cf_account_id,
                        cf_api_token,
                        cf_model,
                    )
                    return {
                        "ok": True,
                        "provider": "cloudflare",
                        "model": cf_model,
                        "image_bytes": raw,
                        "ext": ext,
                        "mime": mime,
                        "aspect_ratio": ratio,
                        "width": width,
                        "height": height,
                        "fallback_used": False,
                    }
                except Exception as exc:
                    errors.append(f"Cloudflare: {_sanitize_error_text(exc, cf_api_token, cf_account_id)}")

            if has_nv:
                try:
                    raw, ext, mime = await _generate_via_nvidia(
                        session,
                        clean_prompt,
                        width,
                        height,
                        nv_api_key,
                        nv_model,
                    )
                    return {
                        "ok": True,
                        "provider": "nvidia",
                        "model": nv_model,
                        "image_bytes": raw,
                        "ext": ext,
                        "mime": mime,
                        "aspect_ratio": ratio,
                        "width": width,
                        "height": height,
                        "fallback_used": has_cf,
                    }
                except Exception as exc:
                    errors.append(f"NVIDIA NIM: {_sanitize_error_text(exc, nv_api_key)}")

        detail = "；".join(errors) if errors else "生圖服務暫時無法使用"
        return {
            "ok": False,
            "error": f"圖片生成失敗：{_sanitize_error_text(detail, cf_api_token, cf_account_id, nv_api_key)}",
        }

    if sem is None:
        return await _run_backends()
    async with sem:
        return await _run_backends()
