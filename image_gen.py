"""
Image generation client for LuminariaSUD.

Optional module: if image_gen_config.json has enabled=false, nothing is generated.
Uses A1111-compatible API (txt2img endpoint).
"""
import json
import os
import urllib.request
import urllib.parse
from pathlib import Path

CONFIG_FILE = Path("data/image_gen_config.json")
CACHE_DIR = Path("state/images")


def load_config():
    """Load image generation config. Returns None if disabled or missing."""
    if not CONFIG_FILE.exists():
        return None
    try:
        with open(CONFIG_FILE) as f:
            cfg = json.load(f)
        if not cfg.get("enabled", False):
            return None
        return cfg
    except Exception:
        return None


def generate_image(prompt, negative_prompt="", resolution=(512, 512), steps=20, cfg_scale=7.0):
    """
    Generate an image via A1111-compatible API.
    
    Returns:
        dict: {"success": bool, "image_path": str or None, "error": str or None}
    """
    cfg = load_config()
    if not cfg:
        return {"success": False, "error": "Image generation is disabled."}
    
    api_url = cfg.get("api_url", "http://127.0.0.1:7860")
    txt2img_url = f"{api_url}/sdapi/v1/txt2img"
    
    payload = {
        "prompt": prompt,
        "negative_prompt": negative_prompt,
        "steps": steps,
        "cfg_scale": cfg_scale,
        "width": resolution[0],
        "height": resolution[1],
    }
    
    try:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            txt2img_url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            result = json.loads(resp.read().decode("utf-8"))
        
        # A1111 returns base64-encoded images in "images" array
        images_b64 = result.get("images", [])
        if not images_b64:
            return {"success": False, "error": "No images returned from API."}
        
        # Decode and save the first image
        import base64
        img_data = base64.b64decode(images_b64[0])
        
        # Ensure cache directory exists
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        
        # Save with a deterministic name based on prompt hash
        import hashlib
        prompt_hash = hashlib.md5(prompt.encode()).hexdigest()[:12]
        img_path = CACHE_DIR / f"{prompt_hash}.png"
        with open(img_path, "wb") as f:
            f.write(img_data)
        
        return {"success": True, "image_path": str(img_path)}
    
    except Exception as e:
        return {"success": False, "error": f"Image generation failed: {str(e)}"}


def get_cached_image(prompt):
    """Check if an image is already cached for this prompt."""
    import hashlib
    prompt_hash = hashlib.md5(prompt.encode()).hexdigest()[:12]
    img_path = CACHE_DIR / f"{prompt_hash}.png"
    if img_path.exists():
        return str(img_path)
    return None


def clear_cache():
    """Clear all cached images."""
    import shutil
    if CACHE_DIR.exists():
        shutil.rmtree(CACHE_DIR)
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
